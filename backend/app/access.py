from psycopg import sql
from app.db import connect_database


PROJECT_IS_MEMBER = sql.SQL("""
    EXISTS (
        SELECT 1
        FROM project_memberships AS m
        WHERE m.project_id = p.id
          AND m.user_id = %(viewer_id)s
    )
""")

PROJECT_VISIBLE = sql.SQL(
    "(p.visibility = 'company' OR {})"
).format(PROJECT_IS_MEMBER)

DOCUMENT_VISIBLE = sql.SQL("""
    (
        d.status = 'ready'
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
    )
""").format(project_visible=PROJECT_VISIBLE)

VISIBLE_DOCUMENT_COUNT_SQL = sql.SQL("""
    SELECT count(*)
    FROM documents AS d
    WHERE d.id = ANY(%(document_ids)s)
      AND {document_visible}
""").format(document_visible=DOCUMENT_VISIBLE)

VISIBLE_PROJECT_SQL = sql.SQL("""
    SELECT 1
    FROM projects AS p
    WHERE p.id = %(project_id)s
      AND {project_visible}
""").format(project_visible=PROJECT_VISIBLE)


def project_is_visible(*, viewer_id: int, project_id: int) -> bool:
    parameters = {"viewer_id": viewer_id, "project_id": project_id}
    with connect_database() as connection:
        row = connection.execute(VISIBLE_PROJECT_SQL, parameters).fetchone()
    return row is not None

def all_documents_visible(*, viewer_id: int, document_ids: set[int]) -> bool:
    parameters = {
        "viewer_id": viewer_id,
        "document_ids": list(document_ids),
    }
    with connect_database() as connection:
        (visible_count,) = connection.execute(
            VISIBLE_DOCUMENT_COUNT_SQL, parameters
        ).fetchone()

    return visible_count == len(document_ids)