import json
from typing import Any

from psycopg import sql
from psycopg.rows import dict_row

from app.db import connect_database
from app.access import DOCUMENT_VISIBLE


RETRIEVE_CHUNKS_SQL = sql.SQL("""
    SELECT
        c.document_id,
        c.ordinal,
        d.title AS document_title,
        c.text,
        c.page_spans,
        c.embedding <=> %(query_embedding)s::vector(1536) AS distance
    FROM document_chunks AS c
    JOIN documents AS d ON d.id = c.document_id
    WHERE {document_visible}
      AND c.embedding IS NOT NULL
      AND (%(project_id)s::integer IS NULL OR d.project_id = %(project_id)s)
    ORDER BY distance ASC, c.document_id ASC, c.ordinal ASC
    LIMIT %(limit)s
""").format(document_visible=DOCUMENT_VISIBLE)


def retrieve_chunks(
    *,
    viewer_id: int,
    query_embedding: list[float],
    limit: int,
    project_id: int | None = None,
) -> list[dict[str, Any]]:
    if not any(query_embedding):
        raise ValueError("Cosine distance requires a nonzero query embedding.")

    parameters = {
        "viewer_id": viewer_id,
        "query_embedding": json.dumps(query_embedding, allow_nan=False),
        "limit": limit,
        "project_id": project_id,
    }
    with connect_database() as connection:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(RETRIEVE_CHUNKS_SQL, parameters)
            return cursor.fetchall()