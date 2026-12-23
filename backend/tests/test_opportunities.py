import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo
from app.seed_opportunities import main as seed_opportunities


OPPORTUNITIES = "/api/v1/opportunities"
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


@pytest.fixture
def demo_database(migration_schema, monkeypatch):
    for category in ("REQUIRED", "PREFERRED", "INTERESTS"):
        monkeypatch.delenv(f"OPPORTUNITY_MATCH_{category}_WEIGHT", raising=False)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    seed_demo()
    seed_opportunities()
    return migration_schema


def sign_in(client, email=DEMO_EMAIL):
    response = client.post("/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert response.status_code == 204


def fetch_page(client, **params):
    response = client.get(OPPORTUNITIES, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_opportunity_routes_require_sign_in():
    with TestClient(app) as client:
        assert client.get(OPPORTUNITIES).status_code == 401
        assert client.get(f"{OPPORTUNITIES}/1").status_code == 401


def test_default_ranking_paginates_after_scoring(demo_database):
    with TestClient(app) as client:
        sign_in(client)
        first = fetch_page(client, page_size=2)
        second = fetch_page(client, page=2, page_size=2)
        third = fetch_page(client, page=3, page_size=2)
        empty = fetch_page(client, page=4, page_size=2)

    assert [item["match"]["score"] for item in first["items"]] == [100, 80]
    assert [item["match"]["score"] for item in second["items"]] == [70, 50]
    assert [item["match"]["score"] for item in third["items"]] == [0, None]
    assert [page["has_more"] for page in (first, second, third, empty)] == [True, True, False, False]
    assert all(page["total"] == 6 for page in (first, second, third, empty))
    assert first["profile_empty"] is False
    assert empty["items"] == []


def test_list_and_detail_agree_on_breakdown_and_eligibility(demo_database):
    with TestClient(app) as client:
        sign_in(client)
        all_results = fetch_page(client, status="all")
        assert all_results["total"] == 7
        items = {item["title"]: item for item in all_results["items"]}
        onboarding = items["Build an onboarding checklist"]
        closed = items["Automate adoption reports"]
        response = client.get(f'{OPPORTUNITIES}/{onboarding["id"]}')
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        detail = response.json()
        assert "Python and SQL" in detail.pop("description")
        assert detail == onboarding

    assert onboarding["match"]["score"] == 70
    assert onboarding["match"]["required_skills"] == {
        "matched": ["python"],
        "missing": ["sql"],
        "earned_points": 30.0,
        "available_points": 60.0,
    }
    assert (onboarding["eligible"], onboarding["eligibility_reason"]) == (True, "open")
    assert closed["match"]["score"] == 100
    assert (closed["eligible"], closed["eligibility_reason"]) == (False, "closed")


def test_opportunity_filters_and_newest_sort(demo_database):
    usage_id, = demo_database.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-usage-reports'"
    ).fetchone()
    with TestClient(app) as client:
        sign_in(client)
        found = fetch_page(client, q="  CHECKLIST python  ", skill=["Django", "SQL"])
        assert [item["title"] for item in found["items"]] == ["Build an onboarding checklist"]

        scoped = fetch_page(client, project_id=usage_id, skill=["django", " SQL "])
        assert [item["title"] for item in scoped["items"]] == [
            "Build a Python usage dashboard",
            "Improve data quality checks",
            "Draft a data migration checklist",
        ]
        closed = fetch_page(client, status="closed", project_id=usage_id, q="adoption")
        assert [item["title"] for item in closed["items"]] == ["Automate adoption reports"]
        newest = fetch_page(client, sort="newest", page_size=1)
        assert newest["items"][0]["title"] == "Plan the next onboarding sprint"
        assert fetch_page(client, q="nonexistent term")["total"] == 0
        for params in ({"status": "unknown"}, {"sort": "unknown"}, {"page": 0}, {"page_size": 101}):
            assert client.get(OPPORTUNITIES, params=params).status_code == 422


def test_opportunity_reads_follow_project_access_changes(demo_database):
    opportunity_id, project_id = demo_database.execute(
        "SELECT id, project_id FROM opportunities WHERE slug = 'cb-demo-risk-review'"
    ).fetchone()
    ravi_id, = demo_database.execute(
        "SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)
    ).fetchone()
    path = f"{OPPORTUNITIES}/{opportunity_id}"
    with TestClient(app) as ravi, TestClient(app) as maya:
        sign_in(ravi)
        sign_in(maya, SECOND_DEMO_EMAIL)
        assert fetch_page(ravi, project_id=project_id)["total"] == 0
        denied = ravi.get(path)
        missing = ravi.get(f"{OPPORTUNITIES}/2147483647")
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json() == {"detail": "Opportunity unavailable"}
        assert denied.headers["cache-control"] == "no-store"

        allowed = maya.get(path)
        assert allowed.status_code == 200
        assert allowed.json()["match"]["score"] == 100
        assert fetch_page(maya, project_id=project_id)["total"] == 1

        demo_database.execute(
            "INSERT INTO project_memberships (project_id, user_id) VALUES (%s, %s)",
            (project_id, ravi_id),
        )
        assert ravi.get(path).status_code == 200
        demo_database.execute(
            "DELETE FROM project_memberships WHERE project_id = %s AND user_id = %s",
            (project_id, ravi_id),
        )
        assert ravi.get(path).status_code == 404
        assert fetch_page(ravi, project_id=project_id)["total"] == 0


def test_shared_weight_changes_sort_visible_ties_by_newest(demo_database, monkeypatch):
    monkeypatch.setenv("OPPORTUNITY_MATCH_PREFERRED_WEIGHT", "29")
    monkeypatch.setenv("OPPORTUNITY_MATCH_INTERESTS_WEIGHT", "9999")
    with TestClient(app) as client:
        sign_in(client)
        ranked = fetch_page(client, page_size=3)["items"]
        assert [item["match"]["score"] for item in ranked] == [100, 100, 100]
        assert [item["title"] for item in ranked] == [
            "Build an onboarding checklist",
            "Improve data quality checks",
            "Build a Python usage dashboard",
        ]
        detail = client.get(f'{OPPORTUNITIES}/{ranked[0]["id"]}')
        assert detail.status_code == 200
        assert detail.json()["match"] == ranked[0]["match"]


def test_empty_profile_is_reported_without_changing_eligibility(demo_database):
    with TestClient(app) as client:
        sign_in(client)
        for table in ("user_skills", "user_interests"):
            # The table names are the two fixed matching relations above.
            demo_database.execute(
                f"DELETE FROM {table} WHERE user_id = (SELECT id FROM users WHERE email = %s)",
                (DEMO_EMAIL,),
            )
        page = fetch_page(client)

    assert page["profile_empty"] is True
    assert [item["match"]["score"] for item in page["items"]] == [0, 0, 0, 0, 0, None]
    assert all(item["eligible"] for item in page["items"])
