import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

from app.access import project_is_visible
from app.opportunity_matching import calculate_match, evaluate_eligibility
from app.seed_demo import DEMO_EMAIL, SECOND_DEMO_EMAIL, main as seed_demo
from app.seed_opportunities import main as seed_opportunities


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


def test_opportunity_migration_and_repeatable_seed(migration_schema):
    db = migration_schema
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0007_add_audit_events")
    seed_demo()
    command.upgrade(config, "head")
    seed_opportunities()
    seed_opportunities()

    ravi_id, = db.execute("SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)).fetchone()
    maya_id, = db.execute("SELECT id FROM users WHERE email = %s", (SECOND_DEMO_EMAIL,)).fetchone()
    profile_skills, profile_tags = db.execute(
        """
        SELECT ARRAY(SELECT skill_id FROM user_skills WHERE user_id = %(user_id)s),
               ARRAY(SELECT tag_id FROM user_interests WHERE user_id = %(user_id)s)
        """,
        {"user_id": ravi_id},
    ).fetchone()
    assert len(profile_skills) == 2
    assert len(profile_tags) == 2

    listings = db.execute(
        """
        SELECT o.slug, o.project_id, o.status,
               ARRAY(SELECT skill_id FROM opportunity_skills
                     WHERE opportunity_id = o.id AND requirement = 'required'),
               ARRAY(SELECT skill_id FROM opportunity_skills
                     WHERE opportunity_id = o.id AND requirement = 'preferred'),
               ARRAY(SELECT tag_id FROM opportunity_tags WHERE opportunity_id = o.id)
        FROM opportunities AS o
        """
    ).fetchall()
    assert len(listings) == 8
    outcomes = {}
    for slug, project_id, status, required, preferred, tags in listings:
        visible = project_is_visible(viewer_id=ravi_id, project_id=project_id)
        if not visible:
            assert slug == "cb-demo-risk-review"
            assert project_is_visible(viewer_id=maya_id, project_id=project_id)
            continue
        match = calculate_match(
            profile_skill_ids=profile_skills, profile_tag_ids=profile_tags,
            required_skill_ids=required, preferred_skill_ids=preferred, interest_tag_ids=tags,
        )
        eligibility = evaluate_eligibility(status=status, project_visible=visible)
        outcomes[slug] = (match.score, eligibility.eligible)

    assert outcomes == {
        "cb-demo-onboarding-checklist": (70, True),
        "cb-demo-usage-dashboard": (100, True),
        "cb-demo-adoption-reports": (100, False),
        "cb-demo-data-quality-checks": (80, True),
        "cb-demo-migration-checklist": (50, True),
        "cb-demo-forecast-capacity": (0, True),
        "cb-demo-next-onboarding-sprint": (None, True),
    }

    listing_id, = db.execute(
        "SELECT id FROM opportunities WHERE slug = 'cb-demo-onboarding-checklist'"
    ).fetchone()
    skill_id, = db.execute("SELECT id FROM skills WHERE name = 'python'").fetchone()
    with pytest.raises(CheckViolation, match="ck_opportunities_status"):
        db.execute("UPDATE opportunities SET status = 'invalid' WHERE id = %s", (listing_id,))
    with pytest.raises(ForeignKeyViolation, match="fk_opportunities_project_id"):
        db.execute("UPDATE opportunities SET project_id = -1 WHERE id = %s", (listing_id,))
    with pytest.raises(UniqueViolation, match="pk_opportunity_skills"):
        db.execute(
            "INSERT INTO opportunity_skills VALUES (%s, %s, 'preferred')",
            (listing_id, skill_id),
        )

    db.execute("UPDATE opportunities SET status = 'closed' WHERE id = %s", (listing_id,))
    seed_opportunities()
    assert db.execute("SELECT status FROM opportunities WHERE id = %s", (listing_id,)).fetchone() == ("closed",)

    command.downgrade(config, "0007_add_audit_events")
    assert db.execute("SELECT to_regclass('opportunities')").fetchone() == (None,)
    assert db.execute("SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)).fetchone() == (ravi_id,)
    command.upgrade(config, "head")
    assert db.execute("SELECT count(*) FROM opportunities").fetchone() == (0,)
