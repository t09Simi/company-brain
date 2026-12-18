from typing import Annotated, Literal

import psycopg
from fastapi import (
    APIRouter, Cookie, File, Form, HTTPException, Request, Response, UploadFile,
)
from psycopg import sql
from psycopg.rows import dict_row

from app.auth import SESSION_COOKIE, require_current_user, require_session_write
from app.db import connect_database
from app.pdf_validation import validate_pdf
from app.audit import record_access_unavailable
from app.access import DOCUMENT_VISIBLE, PROJECT_VISIBLE

router = APIRouter()

def save_document(
    *,
    title: str,
    classification: str,
    project_id: int | None,
    uploaded_by: int,
    pdf_bytes: bytes,
    group_ids: list[int],
) -> int:
    with connect_database() as connection, connection.cursor() as cursor:
        check_upload_references(
            cursor,
            project_id=project_id,
            curator_id=uploaded_by,
            group_ids=group_ids,
        )
        cursor.execute(
            """
            INSERT INTO documents
                (title, classification, project_id, uploaded_by, pdf_bytes)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (title, classification, project_id, uploaded_by, pdf_bytes),
        )
        document_id = cursor.fetchone()[0]

        if group_ids:
            cursor.executemany(
                """
                INSERT INTO document_group_grants (document_id, group_id)
                VALUES (%s, %s)
                """,
                [(document_id, group_id) for group_id in group_ids],
            )

    return document_id

@router.post("/documents", status_code=201)
def upload_document(
    request: Request,
    response: Response,
    upload: Annotated[UploadFile, File()],
    title: Annotated[str, Form()],
    classification: Annotated[Literal["company", "restricted"], Form()],
    project_id: Annotated[int | None, Form(gt=0)] = None,
    group_ids: Annotated[list[int] | None, Form()] = None,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    curator = require_current_user(session)
    if curator.role != "curator":
        raise HTTPException(403, "Only curators can upload documents.")
    require_session_write(request, session)

    title = title.strip()
    if not title:
        raise HTTPException(422, "Enter a document title.")

    selected_groups = sorted(set(group_ids or []))
    if classification == "restricted" and not selected_groups:
        raise HTTPException(422, "Choose at least one access group.")
    if classification == "company" and selected_groups:
        raise HTTPException(422, "Access groups apply only to restricted documents.")

    pdf_bytes = validate_pdf(upload.file)

    try:
        document_id = save_document(
            title=title,
            classification=classification,
            project_id=project_id,
            uploaded_by=curator.id,
            pdf_bytes=pdf_bytes,
            group_ids=selected_groups,
        )
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(
            409, "An upload reference changed. Refresh your selections and try again."
        ) from exc
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled) as exc:
        raise HTTPException(503, "Document upload temporarily unavailable.") from exc

    response.headers["Cache-Control"] = "no-store"
    return {
        "id": document_id,
        "title": title,
        "classification": classification,
        "project_id": project_id,
        "status": "pending",
    }

def check_upload_references(
    cursor,
    *,
    project_id: int | None,
    curator_id: int,
    group_ids: list[int],
) -> None:
    if project_id is not None:
        cursor.execute(
            sql.SQL(
                """
                SELECT 1
                FROM projects AS p
                WHERE p.id = %(project_id)s AND {visible}
                """
            ).format(visible=PROJECT_VISIBLE),
            {"project_id": project_id, "viewer_id": curator_id},
        )
        if cursor.fetchone() is None:
            raise HTTPException(404, "Project not found.")

    if group_ids:
        cursor.execute(
            "SELECT id FROM access_groups WHERE id = ANY(%s)",
            (group_ids,),
        )
        found_ids = {row[0] for row in cursor.fetchall()}
        if found_ids != set(group_ids):
            raise HTTPException(422, "One or more access groups are invalid.")

@router.get("/document-upload-options")
def document_upload_options(
    response: Response,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    curator = require_current_user(session)
    if curator.role != "curator":
        raise HTTPException(403, "Only curators can view upload options.")

    try:
        with connect_database() as connection:
            rows = connection.execute(
                "SELECT id, name FROM access_groups ORDER BY name, id"
            ).fetchall()
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled) as exc:
        raise HTTPException(503, "Upload options temporarily unavailable.") from exc

    response.headers["Cache-Control"] = "no-store"
    return {"groups": [{"id": group_id, "name": name} for group_id, name in rows]}

@router.get("/documents/{document_id}")
def get_document(
    document_id: int,
    response: Response,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    viewer = require_current_user(session)

    statement = sql.SQL("""
        SELECT d.id, d.title, d.classification, d.status,
               d.project_id, d.created_at
        FROM documents AS d
        WHERE d.id = %(document_id)s
          AND {document_visible}
    """).format(document_visible=DOCUMENT_VISIBLE)

    try:
        with connect_database() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    statement,
                    {"document_id": document_id, "viewer_id": viewer.id},
                )
                document = cursor.fetchone()
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled) as exc:
        raise HTTPException(503, "Document temporarily unavailable.") from exc

    if document is None:
        request_id = record_access_unavailable(
            actor_user_id=viewer.id,
            action="document.metadata.read",
            resource_id=str(document_id),
        )
        raise HTTPException(
            404,
            "Document not found.",
            headers={"Cache-Control": "no-store", "X-Request-ID": request_id},
        )

    response.headers["Cache-Control"] = "no-store"
    return document

@router.get("/documents/{document_id}/status")
def get_document_status(
    document_id: int,
    response: Response,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    viewer = require_current_user(session)
    no_store = {"Cache-Control": "no-store"}

    try:
        with connect_database() as connection:
            row = connection.execute(
                """
                SELECT status, failure_reason
                FROM documents
                WHERE id = %s AND uploaded_by = %s
                """,
                (document_id, viewer.id),
            ).fetchone()
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled) as exc:
        raise HTTPException(
            503, "Processing status temporarily unavailable.", headers=no_store
        ) from exc

    if row is None:
        raise HTTPException(404, "Document not found.", headers=no_store)

    status, failure_reason = row
    failure_message = None
    if status == "extracted" and failure_reason == "indexing_retry":
        failure_message = "Text extracted. Indexing will retry shortly."
    elif status == "failed":
        if failure_reason == "no_extractable_text":
            failure_message = (
            "We couldn't extract any text from this PDF. "
            "Please upload a PDF with selectable text."
        )
        elif failure_reason == "indexing_failed":
            failure_message = "Text extracted, but indexing failed."
        else:
            failure_message = "We couldn't process this PDF. Please try again."

    response.headers.update(no_store)
    return {"status": status, "failure_message": failure_message}

@router.get("/documents/{document_id}/chunks/{ordinal}")
def get_source_preview(
    document_id: int,
    ordinal: int,
    response: Response,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    viewer = require_current_user(session)
    no_store = {"Cache-Control": "no-store"}

    statement = sql.SQL("""
        SELECT d.id AS document_id, d.title AS document_title,
               c.ordinal, c.text AS excerpt, c.page_spans
        FROM document_chunks AS c
        JOIN documents AS d ON d.id = c.document_id
        WHERE d.id = %(document_id)s
          AND c.ordinal = %(ordinal)s
          AND {document_visible}
    """).format(document_visible=DOCUMENT_VISIBLE)

    try:
        with connect_database() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    statement,
                    {
                        "document_id": document_id,
                        "ordinal": ordinal,
                        "viewer_id": viewer.id,
                    },
                )
                preview = cursor.fetchone()
    except (psycopg.OperationalError, psycopg.errors.QueryCanceled) as exc:
        raise HTTPException(
            503, "Source preview temporarily unavailable.", headers=no_store
        ) from exc

    if preview is None:
        request_id = record_access_unavailable(
            actor_user_id=viewer.id,
            action="document.preview.read",
            resource_id=f"{document_id}:{ordinal}",
        )
        raise HTTPException(
            404,
            "Source not found.",
            headers={**no_store, "X-Request-ID": request_id},
        )

    response.headers.update(no_store)
    return preview