"""Seed the fictional Harbor Operations interview demo."""

import os
from datetime import UTC, datetime

from argon2 import PasswordHasher

from app.db import connect_database
from app.seed_opportunities import DemoOpportunity, _seed_opportunity, _seed_profile


ACCOUNTS = (
    ("nora@interview.example.test", "Nora Chen", "curator", "CB15_CURATOR_PASSWORD"),
    ("eli@interview.example.test", "Eli Morgan", "employee", "CB15_EMPLOYEE_PASSWORD"),
    ("imani@interview.example.test", "Imani Brooks", "employee", "CB15_LEAD_PASSWORD"),
)
PROJECTS = (
    ("harbor-sensors", "Harbor Sensor Rollout", "Pilot water-level sensors and field reporting at the harbor.", "company"),
    ("offshore-calibration", "Offshore Calibration Planning", "Plan acceptance tests for the offshore calibration trial.", "restricted"),
)
POSTED_AT = datetime(2026, 1, 15, tzinfo=UTC)
OPPORTUNITIES = (
    DemoOpportunity(
        "harbor-dashboard", "harbor-sensors", "Build a harbor sensor status dashboard",
        "Use Python and SQL to show sensor uptime and maintenance reports.", POSTED_AT,
        required=("python",), preferred=("sql",), interests=("sensor operations",),
    ),
    DemoOpportunity(
        "harbor-runbooks", "harbor-sensors", "Verify sensor maintenance runbooks",
        "Check that field procedures cover sensor outages and safe handoff.", POSTED_AT,
        required=("python",), interests=("sensor operations",),
    ),
    DemoOpportunity(
        "offshore-acceptance", "offshore-calibration", "Plan calibration acceptance tests",
        "Draft the acceptance checklist for the offshore calibration trial.", POSTED_AT,
        required=("sql",),
    ),
)


def main() -> None:
    passwords = {variable: os.environ.get(variable, "") for _, _, _, variable in ACCOUNTS}
    for variable, password in passwords.items():
        if len(password) < 16:
            raise SystemExit(f"Set {variable} to a password of at least 16 characters.")
    if len(set(passwords.values())) != len(ACCOUNTS):
        raise SystemExit("Use a different password for each interview account.")

    hasher = PasswordHasher()
    with connect_database() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext('company-brain:seed-interview'))")
        users = {}
        for email, name, role, variable in ACCOUNTS:
            db.execute(
                """
                INSERT INTO users (email, display_name, role, password_hash)
                VALUES (%s, %s, %s, %s) ON CONFLICT (email) DO NOTHING
                """,
                (email, name, role, hasher.hash(passwords[variable])),
            )
            users[name] = db.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()[0]

        team = db.execute("SELECT id FROM teams WHERE name = 'Harbor Operations' ORDER BY id LIMIT 1").fetchone()
        if team is None:
            team = db.execute("INSERT INTO teams (name) VALUES ('Harbor Operations') RETURNING id").fetchone()

        lead = users["Imani Brooks"]
        curator = users["Nora Chen"]
        employee = users["Eli Morgan"]
        projects = {}
        for slug, name, description, visibility in PROJECTS:
            db.execute(
                """
                INSERT INTO projects (slug, name, description, vertical, status, visibility, team_id, lead_user_id)
                VALUES (%s, %s, %s, 'Operations', 'active', %s, %s, %s)
                ON CONFLICT (slug) DO NOTHING
                """,
                (f"cb-demo-{slug}", name, description, visibility, team[0], lead),
            )
            project_id = db.execute("SELECT id FROM projects WHERE slug = %s", (f"cb-demo-{slug}",)).fetchone()[0]
            projects[slug] = project_id
            members = [lead, curator, employee] if visibility == "company" else [lead, curator]
            db.execute(
                """
                INSERT INTO project_memberships (project_id, user_id)
                SELECT %s, unnest(%s::int[]) ON CONFLICT DO NOTHING
                """,
                (project_id, members),
            )

        db.execute("INSERT INTO access_groups (name) VALUES ('Harbor Calibration') ON CONFLICT (name) DO NOTHING")
        db.execute(
            """
            INSERT INTO access_group_memberships (user_id, group_id)
            SELECT %s, id FROM access_groups WHERE name = 'Harbor Calibration' ON CONFLICT DO NOTHING
            """,
            (curator,),
        )
        db.execute("INSERT INTO skills (name) VALUES ('python'), ('sql') ON CONFLICT DO NOTHING")
        db.execute("INSERT INTO tags (name) VALUES ('sensor operations') ON CONFLICT DO NOTHING")
        db.execute(
            """
            INSERT INTO project_skills (project_id, skill_id, requirement)
            SELECT %s, id, CASE name WHEN 'python' THEN 'required' ELSE 'preferred' END
            FROM skills WHERE name IN ('python', 'sql') ON CONFLICT DO NOTHING
            """,
            (projects["harbor-sensors"],),
        )
        _seed_profile(db, employee, ("python",), ("sensor operations",))
        for opportunity in OPPORTUNITIES:
            _seed_opportunity(db, projects[opportunity.project], opportunity)

    print("Harbor Operations interview accounts, projects, and opportunities are ready.")


if __name__ == "__main__":
    main()
