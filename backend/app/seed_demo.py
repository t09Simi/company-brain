from argon2 import PasswordHasher

from app.db import connect_database

DEMO_EMAIL = "ravi@example.test"
DEMO_PASSWORD = "CompanyBrainDemo-2026"
SECOND_DEMO_EMAIL = "maya@example.test"
TEAM_NAME = "Company Brain Demo Studio"
PROJECTS = (
    ("onboarding-ai", "AI Onboarding Assistant", "Build Python and SQL tools to answer employee onboarding questions.", "People Ops", "active", "company", ("python", "sql"), ("postgresql",)),
    ("service-health", "Service Health Dashboard", "Summarize uptime and incident trends for internal services.", "Platform", "active", "company", ("java", "sql"), ("postgresql",)),
    ("support-routing", "Support Request Routing", "Route employee help requests to the right support team.", "Operations", "planned", "company", ("python",), ("fastapi",)),
    ("learning-catalog", "Learning Catalog", "Help employees find internal courses and workshops.", "People Ops", "active", "company", ("typescript",), ("react",)),
    ("inventory-sync", "Inventory Sync", "Synchronize stock levels from regional demo warehouses.", "Operations", "completed", "company", ("java",), ("mysql",)),
    ("usage-reports", "Usage Reports", "Publish Python and SQL reports on internal tool adoption.", "Platform", "active", "company", ("python", "java", "sql"), ("postgresql",)),
    ("risk-planning", "Risk Planning Pilot", "Use Python to evaluate access-controlled planning scenarios.", "Risk", "planned", "restricted", ("python", "risk modeling"), ("postgresql",)),
    ("incident-review", "Incident Review Practice", "Practice incident handoffs with invited project members.", "Platform", "planned", "restricted", ("sql",), ("postgresql",)),
)


def main() -> None:
    hasher = PasswordHasher()
    with connect_database() as connection:
        # Serialize demo runs because team names have no unique constraint.
        connection.execute("SELECT pg_advisory_xact_lock(hashtext('company-brain:seed-demo'))")
        for email, name in ((DEMO_EMAIL, "Ravi"), (SECOND_DEMO_EMAIL, "Maya")):
            connection.execute(
                """
                INSERT INTO users (email, display_name, password_hash)
                VALUES (%s, %s, %s) ON CONFLICT (email) DO NOTHING
                """,
                (email, name, hasher.hash(DEMO_PASSWORD)),
            )
        ravi_id = connection.execute("SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)).fetchone()[0]
        maya_id = connection.execute("SELECT id FROM users WHERE email = %s", (SECOND_DEMO_EMAIL,)).fetchone()[0]

        connection.execute(
            """
            UPDATE users
            SET role = CASE WHEN id = %s THEN 'curator' ELSE 'employee' END
            WHERE id IN (%s, %s)
            """,
            (maya_id, maya_id, ravi_id),
        )
        connection.execute(
            """
            INSERT INTO access_groups (name)
            VALUES ('Finance'), ('Engineering')
            ON CONFLICT (name) DO NOTHING
            """
        )
        connection.execute(
            """
            INSERT INTO access_group_memberships (user_id, group_id)
            SELECT membership.user_id, g.id
            FROM (VALUES (%s, 'Finance'), (%s, 'Engineering'))
                 AS membership(user_id, group_name)
            JOIN access_groups AS g ON g.name = membership.group_name
            ON CONFLICT (user_id, group_id) DO NOTHING
            """,
            (maya_id, ravi_id),
        )

        team = connection.execute(
            "SELECT id FROM teams WHERE name = %s ORDER BY id LIMIT 1", (TEAM_NAME,)
        ).fetchone()
        if team is None:
            team = connection.execute("INSERT INTO teams (name) VALUES (%s) RETURNING id", (TEAM_NAME,)).fetchone()

        for slug, name, description, vertical, status, visibility, skills, technologies in PROJECTS:
            project = connection.execute(
                """
                INSERT INTO projects (slug, name, description, vertical, status, visibility, team_id, lead_user_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (slug) DO NOTHING RETURNING id
                """,
                (f"cb-demo-{slug}", name, description, vertical, status, visibility, team[0], maya_id),
            ).fetchone()
            if project is None:
                continue
            project_id = project[0]
            members = (maya_id, ravi_id) if slug in {"onboarding-ai", "incident-review"} else (maya_id,)
            connection.execute(
                "INSERT INTO project_memberships (project_id, user_id) SELECT %s, unnest(%s::int[])",
                (project_id, list(members)),
            )
            for index, skill in enumerate(skills):
                connection.execute("INSERT INTO skills (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (skill,))
                connection.execute(
                    """
                    INSERT INTO project_skills (project_id, skill_id, requirement)
                    SELECT %s, id, %s FROM skills WHERE name = %s
                    """,
                    (project_id, "required" if index == 0 else "preferred", skill),
                )
            for technology in technologies:
                connection.execute(
                    "INSERT INTO technologies (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (technology,)
                )
                connection.execute(
                    """
                    INSERT INTO project_technologies (project_id, technology_id)
                    SELECT %s, id FROM technologies WHERE name = %s
                    """,
                    (project_id, technology),
                )

    print(f"Demo projects and accounts are ready for {DEMO_EMAIL} and {SECOND_DEMO_EMAIL}.")


if __name__ == "__main__":
    main()
