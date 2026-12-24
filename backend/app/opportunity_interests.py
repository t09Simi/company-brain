"""Submit interest, read personal status, and review for an assigned project."""

from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Cookie, Depends, HTTPException, Path, Request, Response
from psycopg import IsolationLevel, sql
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict

from app.access import PROJECT_VISIBLE
from app.audit import record_access_unavailable, record_interest_transition
from app.auth import SESSION_COOKIE, CurrentUser, require_current_user, require_session_write
from app.db import connect_database


router = APIRouter()
Viewer = Annotated[CurrentUser, Depends(require_current_user)]
RecordId = Annotated[int, Path(ge=1, le=2_147_483_647)]
NO_STORE = {"Cache-Control": "no-store"}
RECEIPT_FIELDS = sql.SQL("i.id, i.opportunity_id, i.status, i.created_at, i.reviewed_at")
OWN_INTEREST = sql.SQL("""
    SELECT {fields}
    FROM opportunity_interests AS i
    WHERE i.user_id = %(viewer_id)s AND i.opportunity_id = %(opportunity_id)s
""").format(fields=RECEIPT_FIELDS)
ASSIGNED_LEAD = sql.SQL("p.lead_user_id = %(viewer_id)s")


class InterestReceipt(BaseModel):
    id: int
    opportunity_id: int
    status: Literal["submitted", "reviewed"]
    created_at: datetime
    reviewed_at: datetime | None


class PersonalInterest(InterestReceipt):
    opportunity_title: str
    opportunity_status: Literal["open", "closed"]
    project_id: int
    project_name: str


class LeadInterest(InterestReceipt):
    employee_name: str


class PersonalInterests(BaseModel):
    items: list[PersonalInterest]


class LeadInterests(BaseModel):
    items: list[LeadInterest]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["reviewed"]


def require_interest_writer(
    request: Request,
    viewer: Viewer,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> CurrentUser:
    require_session_write(request, session)
    return viewer


Writer = Annotated[CurrentUser, Depends(require_interest_writer)]


@contextmanager
def interest_transaction():
    try:
        with connect_database() as connection:
            connection.isolation_level = IsolationLevel.READ_COMMITTED
            with connection.cursor(row_factory=dict_row) as cursor:
                yield cursor
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled, KeyError) as exc:
        raise HTTPException(503, "Opportunity interest temporarily unavailable", headers=NO_STORE) from exc


def _unavailable_opportunity(viewer_id: int, opportunity_id: int) -> HTTPException:
    record_access_unavailable(
        actor_user_id=viewer_id,
        action="opportunity_interest_access",
        resource_id=str(opportunity_id),
    )
    return HTTPException(404, "Opportunity unavailable", headers=NO_STORE)


def _lock_opportunity(cursor, parameters: dict, *, lead_only: bool = False) -> str:
    # Shared locks let submissions on the same listing proceed concurrently and
    # order mutations against changes to listing status or project assignment.
    row = cursor.execute(
        sql.SQL("""
            SELECT o.status
            FROM opportunities AS o
            JOIN projects AS p ON p.id = o.project_id
            WHERE o.id = %(opportunity_id)s AND {access}
            FOR SHARE OF o, p
        """).format(access=ASSIGNED_LEAD if lead_only else PROJECT_VISIBLE),
        parameters,
    ).fetchone()
    if row is None:
        raise _unavailable_opportunity(parameters["viewer_id"], parameters["opportunity_id"])
    return row["status"]


@router.post("/opportunities/{opportunity_id}/interests", status_code=201, responses={200: {"model": InterestReceipt}})
def submit_interest(opportunity_id: RecordId, response: Response, viewer: Writer) -> InterestReceipt:
    parameters = {"opportunity_id": opportunity_id, "viewer_id": viewer.id}
    created = False
    with interest_transaction() as cursor:
        opportunity_status = _lock_opportunity(cursor, parameters)
        receipt = cursor.execute(OWN_INTEREST, parameters).fetchone()
        if receipt is None:
            if opportunity_status == "closed":
                raise HTTPException(409, "Opportunity is closed", headers=NO_STORE)
            receipt = cursor.execute(
                sql.SQL("""
                    INSERT INTO opportunity_interests AS i (user_id, opportunity_id)
                    VALUES (%(viewer_id)s, %(opportunity_id)s)
                    ON CONFLICT (user_id, opportunity_id) DO NOTHING
                    RETURNING {fields}
                """).format(fields=RECEIPT_FIELDS),
                parameters,
            ).fetchone()
            created = receipt is not None
            if created:
                record_interest_transition(
                    cursor, actor_user_id=viewer.id, interest_id=receipt["id"], action="submit",
                )
            else:
                # The insert waited for a concurrent winner. A new statement
                # at read committed can see the row that won the conflict.
                receipt = cursor.execute(OWN_INTEREST, parameters).fetchone()

    response.status_code = 201 if created else 200
    response.headers.update(NO_STORE)
    return InterestReceipt.model_validate(receipt)


@router.get("/me/interests")
def my_interests(response: Response, viewer: Viewer) -> PersonalInterests:
    with interest_transaction() as cursor:
        rows = cursor.execute(
            sql.SQL("""
                SELECT {fields}, o.title AS opportunity_title, o.status AS opportunity_status,
                       p.id AS project_id, p.name AS project_name
                FROM opportunity_interests AS i
                JOIN opportunities AS o ON o.id = i.opportunity_id
                JOIN projects AS p ON p.id = o.project_id
                WHERE i.user_id = %(viewer_id)s AND {visible}
                ORDER BY COALESCE(i.reviewed_at, i.created_at) DESC, i.id DESC
            """).format(fields=RECEIPT_FIELDS, visible=PROJECT_VISIBLE),
            {"viewer_id": viewer.id},
        ).fetchall()

    response.headers.update(NO_STORE)
    return PersonalInterests(items=rows)


@router.get("/opportunities/{opportunity_id}/interests")
def list_interest_for_review(opportunity_id: RecordId, response: Response, viewer: Viewer) -> LeadInterests:
    with interest_transaction() as cursor:
        rows = cursor.execute(
            sql.SQL("""
                SELECT {fields}, u.display_name AS employee_name
                FROM opportunities AS o
                JOIN projects AS p ON p.id = o.project_id
                LEFT JOIN opportunity_interests AS i ON i.opportunity_id = o.id
                LEFT JOIN users AS u ON u.id = i.user_id
                WHERE o.id = %(opportunity_id)s AND {assigned_lead}
                ORDER BY i.status DESC, COALESCE(i.reviewed_at, i.created_at) DESC, i.id DESC
            """).format(fields=RECEIPT_FIELDS, assigned_lead=ASSIGNED_LEAD),
            {"viewer_id": viewer.id, "opportunity_id": opportunity_id},
        ).fetchall()
        if not rows:
            raise _unavailable_opportunity(viewer.id, opportunity_id)

    response.headers.update(NO_STORE)
    return LeadInterests(items=[row for row in rows if row["id"] is not None])


@router.patch("/opportunities/{opportunity_id}/interests/{interest_id}")
def mark_interest_reviewed(
    opportunity_id: RecordId,
    interest_id: RecordId,
    review: ReviewRequest,
    response: Response,
    viewer: Writer,
) -> LeadInterest:
    parameters = {"opportunity_id": opportunity_id, "interest_id": interest_id, "viewer_id": viewer.id}
    with interest_transaction() as cursor:
        _lock_opportunity(cursor, parameters, lead_only=True)
        receipt = cursor.execute(
            sql.SQL("""
                SELECT {fields}, u.display_name AS employee_name
                FROM opportunity_interests AS i
                JOIN users AS u ON u.id = i.user_id
                WHERE i.id = %(interest_id)s AND i.opportunity_id = %(opportunity_id)s
                FOR UPDATE OF i
            """).format(fields=RECEIPT_FIELDS),
            parameters,
        ).fetchone()
        if receipt is None:
            raise HTTPException(404, "Interest unavailable", headers=NO_STORE)
        if receipt["status"] != review.status:
            updated = cursor.execute(
                sql.SQL("""
                    UPDATE opportunity_interests AS i
                    SET status = 'reviewed', reviewed_by_user_id = %(viewer_id)s,
                        reviewed_at = GREATEST(statement_timestamp(), i.created_at)
                    WHERE i.id = %(interest_id)s
                    RETURNING {fields}
                """).format(fields=RECEIPT_FIELDS),
                parameters,
            ).fetchone()
            receipt.update(updated)
            record_interest_transition(
                cursor, actor_user_id=viewer.id, interest_id=interest_id, action="review",
            )

    response.headers.update(NO_STORE)
    return LeadInterest.model_validate(receipt)
