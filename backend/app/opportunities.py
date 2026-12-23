"""Read opportunities and score them for the signed-in employee."""

import os
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from psycopg import IsolationLevel, sql
from psycopg.rows import dict_row
from pydantic import BaseModel

from app.access import PROJECT_VISIBLE
from app.auth import CurrentUser, require_current_user
from app.db import connect_database
from app.opportunity_matching import (
    MatchComponent,
    MatchWeights,
    calculate_match,
    evaluate_eligibility,
)


router = APIRouter()
Viewer = Annotated[CurrentUser, Depends(require_current_user)]
OpportunityStatus = Literal["open", "closed"]
StatusFilter = Literal["open", "closed", "all"]
SortOrder = Literal["match", "newest"]
NO_STORE = {"Cache-Control": "no-store"}

OPPORTUNITY_ROWS = sql.SQL("""
    SELECT o.id, o.title, o.description, o.status, o.posted_at,
           p.id AS project_id, p.name AS project_name,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object(
                   'id', s.id, 'name', s.name, 'requirement', criteria.requirement
               ))
               FROM opportunity_skills AS criteria
               JOIN skills AS s ON s.id = criteria.skill_id
               WHERE criteria.opportunity_id = o.id
           ), '[]'::jsonb) AS skills,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name))
               FROM opportunity_tags AS criteria
               JOIN tags AS t ON t.id = criteria.tag_id
               WHERE criteria.opportunity_id = o.id
           ), '[]'::jsonb) AS tags
    FROM opportunities AS o
    JOIN projects AS p ON p.id = o.project_id
    WHERE {where}
""")

PROFILE_IDS = """
    SELECT ARRAY(SELECT skill_id FROM user_skills WHERE user_id = %(viewer_id)s) AS skill_ids,
           ARRAY(SELECT tag_id FROM user_interests WHERE user_id = %(viewer_id)s) AS tag_ids
"""


class BreakdownComponent(BaseModel):
    matched: list[str]
    missing: list[str]
    earned_points: float
    available_points: float


class MatchBreakdown(BaseModel):
    score: int | None
    required_skills: BreakdownComponent
    preferred_skills: BreakdownComponent
    interests: BreakdownComponent


class OpportunitySummary(BaseModel):
    id: int
    title: str
    project_id: int
    project_name: str
    posted_at: datetime
    status: OpportunityStatus
    match: MatchBreakdown
    eligible: bool
    eligibility_reason: str


class OpportunityDetail(OpportunitySummary):
    description: str


class OpportunityPage(BaseModel):
    items: list[OpportunitySummary]
    total: int
    page: int
    page_size: int
    has_more: bool
    profile_empty: bool


@contextmanager
def opportunity_reader():
    try:
        with connect_database() as connection:
            connection.isolation_level = IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            with connection.cursor(row_factory=dict_row) as cursor:
                yield cursor
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled, KeyError) as exc:
        raise HTTPException(503, "Opportunity information temporarily unavailable", headers=NO_STORE) from exc


def shared_match_weights() -> MatchWeights:
    try:
        return MatchWeights(
            required=int(os.getenv("OPPORTUNITY_MATCH_REQUIRED_WEIGHT", "60")),
            preferred=int(os.getenv("OPPORTUNITY_MATCH_PREFERRED_WEIGHT", "20")),
            interests=int(os.getenv("OPPORTUNITY_MATCH_INTERESTS_WEIGHT", "20")),
        )
    except ValueError as exc:
        raise HTTPException(503, "Match scoring temporarily unavailable", headers=NO_STORE) from exc


Weights = Annotated[MatchWeights, Depends(shared_match_weights)]


def _breakdown(component: MatchComponent, names: dict[int, str]) -> BreakdownComponent:
    return BreakdownComponent(
        matched=sorted(names[item] for item in component.matched_ids),
        missing=sorted(names[item] for item in component.missing_ids),
        earned_points=float(component.earned_points),
        available_points=float(component.available_points),
    )


def _summarize(row: dict, profile: dict, weights: MatchWeights) -> OpportunitySummary:
    required = {
        skill["id"]: skill["name"] for skill in row["skills"] if skill["requirement"] == "required"
    }
    preferred = {
        skill["id"]: skill["name"] for skill in row["skills"] if skill["requirement"] == "preferred"
    }
    tags = {tag["id"]: tag["name"] for tag in row["tags"]}
    match = calculate_match(
        profile_skill_ids=profile["skill_ids"],
        profile_tag_ids=profile["tag_ids"],
        required_skill_ids=required.keys(),
        preferred_skill_ids=preferred.keys(),
        interest_tag_ids=tags.keys(),
        weights=weights,
    )
    eligibility = evaluate_eligibility(status=row["status"], project_visible=True)
    return OpportunitySummary(
        id=row["id"],
        title=row["title"],
        project_id=row["project_id"],
        project_name=row["project_name"],
        status=row["status"],
        posted_at=row["posted_at"],
        match=MatchBreakdown(
            score=match.score,
            required_skills=_breakdown(match.required_skills, required),
            preferred_skills=_breakdown(match.preferred_skills, preferred),
            interests=_breakdown(match.interests, tags),
        ),
        eligible=eligibility.eligible,
        eligibility_reason=eligibility.reason,
    )


@router.get("/opportunities")
def list_opportunities(
    response: Response,
    viewer: Viewer,
    weights: Weights,
    q: Annotated[str, Query(max_length=200)] = "",
    project_id: Annotated[int | None, Query(ge=1)] = None,
    skill: Annotated[list[str] | None, Query(max_length=50)] = None,
    status: StatusFilter = "open",
    sort: SortOrder = "match",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
) -> OpportunityPage:
    conditions = [PROJECT_VISIBLE]
    parameters = {"viewer_id": viewer.id}
    if status != "all":
        conditions.append(sql.SQL("o.status = %(status)s"))
        parameters["status"] = status
    if project_id is not None:
        conditions.append(sql.SQL("o.project_id = %(project_id)s"))
        parameters["project_id"] = project_id
    if terms := q.split():
        conditions.append(sql.SQL("""
            NOT EXISTS (
                SELECT 1 FROM unnest(%(terms)s::text[]) AS terms(value)
                WHERE strpos(lower(o.title), lower(terms.value)) = 0
                  AND strpos(lower(o.description), lower(terms.value)) = 0
            )
        """))
        parameters["terms"] = terms
    if skills := sorted({name.strip().lower() for name in skill or () if name.strip()}):
        conditions.append(sql.SQL("""
            EXISTS (
                SELECT 1 FROM opportunity_skills AS criteria
                JOIN skills AS s ON s.id = criteria.skill_id
                WHERE criteria.opportunity_id = o.id AND s.name = ANY(%(skills)s)
            )
        """))
        parameters["skills"] = skills

    with opportunity_reader() as cursor:
        profile = cursor.execute(PROFILE_IDS, {"viewer_id": viewer.id}).fetchone()
        rows = cursor.execute(
            OPPORTUNITY_ROWS.format(where=sql.SQL(" AND ").join(conditions)), parameters
        ).fetchall()

    ranked = [_summarize(row, profile, weights) for row in rows]
    if sort == "newest":
        ranked.sort(key=lambda item: (item.posted_at, -item.id), reverse=True)
    else:
        ranked.sort(
            key=lambda item: (
                item.match.score if item.match.score is not None else -1,
                item.posted_at,
                -item.id,
            ),
            reverse=True,
        )

    offset = (page - 1) * page_size
    response.headers.update(NO_STORE)
    return OpportunityPage(
        items=ranked[offset:offset + page_size],
        total=len(ranked),
        page=page,
        page_size=page_size,
        has_more=offset + page_size < len(ranked),
        profile_empty=not (profile["skill_ids"] or profile["tag_ids"]),
    )


@router.get("/opportunities/{opportunity_id}")
def opportunity_details(
    opportunity_id: Annotated[int, Path(ge=1)],
    response: Response,
    viewer: Viewer,
    weights: Weights,
) -> OpportunityDetail:
    with opportunity_reader() as cursor:
        row = cursor.execute(
            OPPORTUNITY_ROWS.format(
                where=sql.SQL("o.id = %(opportunity_id)s AND {}").format(PROJECT_VISIBLE)
            ),
            {"viewer_id": viewer.id, "opportunity_id": opportunity_id},
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Opportunity unavailable", headers=NO_STORE)
        profile = cursor.execute(PROFILE_IDS, {"viewer_id": viewer.id}).fetchone()

    summary = _summarize(row, profile, weights)
    response.headers.update(NO_STORE)
    return OpportunityDetail(**summary.model_dump(), description=row["description"])
