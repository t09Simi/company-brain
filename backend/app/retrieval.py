import json
from typing import Any

from psycopg import sql
from psycopg.rows import dict_row

from app.db import connect_database
from app.projects import VISIBLE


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
    WHERE d.status = 'ready'
      AND c.embedding IS NOT NULL
      AND (
          d.classification = 'company'
          OR (
              d.classification = 'restricted'
              AND EXISTS (
                  SELECT 1
                  FROM document_group_grants AS g
                  JOIN access_group_memberships AS m ON m.group_id = g.group_id
                  WHERE g.document_id = d.id
                    AND m.user_id = %(viewer_id)s
              )
          )
      )
      AND (
          d.project_id IS NULL
          OR EXISTS (
              SELECT 1
              FROM projects AS p
              WHERE p.id = d.project_id
                AND {project_visible}
          )
      )
    ORDER BY distance ASC, c.document_id ASC, c.ordinal ASC
    LIMIT %(limit)s
""").format(project_visible=VISIBLE)


def retrieve_chunks(
    *,
    viewer_id: int,
    query_embedding: list[float],
    limit: int,
) -> list[dict[str, Any]]:
    if not any(query_embedding):
        raise ValueError("Cosine distance requires a nonzero query embedding.")

    parameters = {
        "viewer_id": viewer_id,
        "query_embedding": json.dumps(query_embedding, allow_nan=False),
        "limit": limit,
    }
    with connect_database() as connection:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(RETRIEVE_CHUNKS_SQL, parameters)
            return cursor.fetchall()