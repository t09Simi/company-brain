"""Add CB-12 data to the existing local demo."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from psycopg import Connection

from app.db import connect_database
from app.seed_demo import DEMO_EMAIL, SECOND_DEMO_EMAIL


@dataclass(frozen=True)
class DemoOpportunity:
    slug: str
    project: str
    title: str
    description: str
    posted_at: datetime
    required: tuple[str, ...] = ()
    preferred: tuple[str, ...] = ()
    interests: tuple[str, ...] = ()
    status: Literal["open", "closed"] = "open"


DEMO_OPPORTUNITIES = (
    DemoOpportunity(
        slug="onboarding-checklist",
        project="onboarding-ai",
        title="Build an onboarding checklist",
        description="Use Python and SQL to turn recurring onboarding questions into a checklist.",
        posted_at=datetime(2026, 12, 21, tzinfo=UTC),
        required=("python", "sql"),
        preferred=("django",),
        interests=("onboarding",),
    ),
    DemoOpportunity(
        slug="usage-dashboard",
        project="usage-reports",
        title="Build a Python usage dashboard",
        description="Create a dashboard for adoption of internal tools.",
        posted_at=datetime(2026, 12, 12, tzinfo=UTC),
        required=("python",),
        preferred=("django",),
        interests=("reporting",),
    ),
    DemoOpportunity(
        slug="adoption-reports",
        project="usage-reports",
        title="Automate adoption reports",
        description="Publish recurring reports on internal tool adoption.",
        posted_at=datetime(2026, 12, 15, tzinfo=UTC),
        required=("python",),
        preferred=("django",),
        interests=("reporting",),
        status="closed",
    ),
    DemoOpportunity(
        slug="data-quality-checks",
        project="usage-reports",
        title="Improve data quality checks",
        description="Add validation for incomplete usage events in the reporting pipeline.",
        posted_at=datetime(2026, 12, 18, tzinfo=UTC),
        required=("django", "python"),
        preferred=("sql",),
        interests=("reporting",),
    ),
    DemoOpportunity(
        slug="migration-checklist",
        project="usage-reports",
        title="Draft a data migration checklist",
        description="Outline the checks for a small migration of reporting data.",
        posted_at=datetime(2026, 12, 16, tzinfo=UTC),
        required=("python", "sql"),
    ),
    DemoOpportunity(
        slug="forecast-capacity",
        project="usage-reports",
        title="Forecast analytics capacity",
        description="Estimate the reporting team's capacity for upcoming work.",
        posted_at=datetime(2026, 12, 17, tzinfo=UTC),
        required=("forecasting",),
        interests=("capacity planning",),
    ),
    DemoOpportunity(
        slug="next-onboarding-sprint",
        project="onboarding-ai",
        title="Plan the next onboarding sprint",
        description="Help the team prioritize the next round of onboarding improvements.",
        posted_at=datetime(2026, 12, 22, tzinfo=UTC),
    ),
    DemoOpportunity(
        slug="risk-review",
        project="risk-planning",
        title="Review risk planning scenarios",
        description="Review assumptions and document results for the pilot team.",
        posted_at=datetime(2026, 12, 20, tzinfo=UTC),
        required=("risk modeling",),
        interests=("risk",),
    ),
)

DEMO_PROFILES = (
    (DEMO_EMAIL, ("django", "python"), ("onboarding", "reporting")),
    (SECOND_DEMO_EMAIL, ("risk modeling",), ("risk",)),
)


def _seed_catalogs(connection: Connection) -> None:
    skills = {skill for _, profile_skills, _ in DEMO_PROFILES for skill in profile_skills}
    tags = {tag for _, _, profile_tags in DEMO_PROFILES for tag in profile_tags}
    for opportunity in DEMO_OPPORTUNITIES:
        skills.update(opportunity.required)
        skills.update(opportunity.preferred)
        tags.update(opportunity.interests)

    connection.execute(
        "INSERT INTO skills (name) SELECT unnest(%s::text[]) ON CONFLICT (name) DO NOTHING",
        (sorted(skills),),
    )
    connection.execute(
        "INSERT INTO tags (name) SELECT unnest(%s::text[]) ON CONFLICT (name) DO NOTHING",
        (sorted(tags),),
    )


def _seed_profile(connection: Connection, user_id: int, skills: tuple[str, ...], tags: tuple[str, ...]) -> None:
    connection.execute(
        """
        INSERT INTO user_skills (user_id, skill_id)
        SELECT %s, id FROM skills WHERE name = ANY(%s::text[])
        ON CONFLICT (user_id, skill_id) DO NOTHING
        """,
        (user_id, list(skills)),
    )
    connection.execute(
        """
        INSERT INTO user_interests (user_id, tag_id)
        SELECT %s, id FROM tags WHERE name = ANY(%s::text[])
        ON CONFLICT (user_id, tag_id) DO NOTHING
        """,
        (user_id, list(tags)),
    )


def _seed_opportunity(connection: Connection, project_id: int, opportunity: DemoOpportunity) -> None:
    row = connection.execute(
        """
        INSERT INTO opportunities (project_id, slug, title, description, status, posted_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO NOTHING
        RETURNING id
        """,
        (
            project_id, f"cb-demo-{opportunity.slug}", opportunity.title,
            opportunity.description, opportunity.status, opportunity.posted_at,
        ),
    ).fetchone()
    if row is None:
        return
    opportunity_id, = row

    for requirement, skills in (("required", opportunity.required), ("preferred", opportunity.preferred)):
        if skills:
            connection.execute(
                """
                INSERT INTO opportunity_skills (opportunity_id, skill_id, requirement)
                SELECT %s, id, %s FROM skills WHERE name = ANY(%s::text[])
                """,
                (opportunity_id, requirement, list(skills)),
            )
    if opportunity.interests:
        connection.execute(
            """
            INSERT INTO opportunity_tags (opportunity_id, tag_id)
            SELECT %s, id FROM tags WHERE name = ANY(%s::text[])
            """,
            (opportunity_id, list(opportunity.interests)),
        )


def main() -> None:
    with connect_database() as connection:
        emails = [email for email, _, _ in DEMO_PROFILES]
        project_slugs = sorted({f"cb-demo-{opportunity.project}" for opportunity in DEMO_OPPORTUNITIES})
        users = dict(connection.execute("SELECT email, id FROM users WHERE email = ANY(%s)", (emails,)))
        projects = dict(
            connection.execute("SELECT slug, id FROM projects WHERE slug = ANY(%s)", (project_slugs,))
        )
        if len(users) != len(emails) or len(projects) != len(project_slugs):
            raise SystemExit("Run python -m app.seed_demo before seeding CB-12 opportunities.")

        _seed_catalogs(connection)
        for email, skills, tags in DEMO_PROFILES:
            _seed_profile(connection, users[email], skills, tags)
        for opportunity in DEMO_OPPORTUNITIES:
            _seed_opportunity(connection, projects[f"cb-demo-{opportunity.project}"], opportunity)

    print("CB-12 demo opportunities and profile criteria are ready.")


if __name__ == "__main__":
    main()
