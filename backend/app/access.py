from psycopg import sql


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