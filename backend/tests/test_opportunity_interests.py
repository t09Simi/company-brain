import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

from app import opportunity_interests
from app.auth import CSRF_HEADER
from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo
from app.seed_opportunities import main as seed_opportunities


MY_INTERESTS = "/api/v1/me/interests"
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


def migration_config():
    return Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))


@pytest.fixture
def db(migration_schema):
    command.upgrade(migration_config(), "head")
    seed_demo()
    seed_opportunities()
    return migration_schema


def sign_in(client, email=DEMO_EMAIL):
    response = client.post("/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert response.status_code == 204, response.text
    return {CSRF_HEADER: response.headers[CSRF_HEADER]}


def user_id(db, email=DEMO_EMAIL):
    return db.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()[0]


def interest_path(db, slug="usage-dashboard"):
    opportunity_id = db.execute(
        "SELECT id FROM opportunities WHERE slug = %s", (f"cb-demo-{slug}",)
    ).fetchone()[0]
    return f"/api/v1/opportunities/{opportunity_id}/interests"


def submit(client, path, headers):
    response = client.post(path, headers=headers)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def review(client, path, interest_id, headers):
    return client.patch(f"{path}/{interest_id}", json={"status": "reviewed"}, headers=headers)


def test_migration_preserves_cb12_data_and_rejects_invalid_interest_rows(migration_schema):
    db = migration_schema
    config = migration_config()
    command.upgrade(config, "0008_add_opportunities")
    seed_demo()
    seed_opportunities()
    opportunity_id = db.execute("SELECT min(id) FROM opportunities").fetchone()[0]
    employee_id = user_id(db)

    command.upgrade(config, "head")
    insert = "INSERT INTO opportunity_interests (user_id, opportunity_id) VALUES (%s, %s)"
    db.execute(insert, (employee_id, opportunity_id))
    with pytest.raises(UniqueViolation):
        db.execute(insert, (employee_id, opportunity_id))
    with pytest.raises(ForeignKeyViolation):
        db.execute(insert, (employee_id, -1))
    with pytest.raises(CheckViolation):
        db.execute("UPDATE opportunity_interests SET status = 'reviewed'")
    with pytest.raises(CheckViolation):
        db.execute("UPDATE opportunity_interests SET reviewed_at = CURRENT_TIMESTAMP")
    with pytest.raises(CheckViolation):
        db.execute("UPDATE opportunity_interests SET status = 'accepted'")

    command.downgrade(config, "0008_add_opportunities")
    assert db.execute("SELECT to_regclass('opportunity_interests')").fetchone() == (None,)
    assert db.execute("SELECT min(id), count(*) FROM opportunities").fetchone() == (opportunity_id, 8)
    command.upgrade(config, "head")
    assert db.execute("SELECT count(*) FROM opportunity_interests").fetchone() == (0,)


def test_routes_require_sign_in_and_mutations_require_csrf(db):
    path = interest_path(db)
    with TestClient(app) as ravi, TestClient(app) as maya:
        assert ravi.get(MY_INTERESTS).status_code == 401
        assert ravi.get(path).status_code == 401
        assert ravi.post(path).status_code == 401
        assert review(ravi, path, 1, {}).status_code == 401

        ravi_headers = sign_in(ravi)
        assert ravi.post(path).status_code == 403
        assert ravi.post(path, headers={**ravi_headers, "Origin": "https://example.test"}).status_code == 403
        receipt = submit(ravi, path, ravi_headers)
        assert ravi.get(MY_INTERESTS).headers["cache-control"] == "no-store"

        sign_in(maya, SECOND_DEMO_EMAIL)
        assert review(maya, path, receipt["id"], {}).status_code == 403
        assert maya.get(path).json()["items"][0]["status"] == "submitted"


def test_submission_retry_returns_original_even_after_closure(db):
    path = interest_path(db)
    originally_closed = interest_path(db, "adoption-reports")
    with TestClient(app) as ravi:
        headers = sign_in(ravi)
        closed = ravi.post(originally_closed, headers=headers)
        assert closed.status_code == 409
        assert closed.json() == {"detail": "Opportunity is closed"}
        receipt = submit(ravi, path, headers)
        assert (receipt["status"], receipt["reviewed_at"]) == ("submitted", None)
        assert ravi.post(path, headers=headers).json() == receipt

        db.execute("UPDATE opportunities SET status = 'closed' WHERE id = %s", (receipt["opportunity_id"],))
        retry = ravi.post(path, headers=headers)
        assert retry.status_code == 200
        assert retry.headers["cache-control"] == "no-store"
        assert retry.json() == receipt
        item, = ravi.get(MY_INTERESTS).json()["items"]
        assert item["opportunity_status"] == "closed"
        assert item["opportunity_title"] == "Build a Python usage dashboard"
        assert item["project_name"] == "Usage Reports"

    assert db.execute("SELECT count(*) FROM opportunity_interests").fetchone() == (1,)
    assert db.execute("""
        SELECT actor_user_id, outcome FROM audit_events WHERE action = 'opportunity_interest_submit'
    """).fetchall() == [(user_id(db), "success")]


def test_concurrent_submissions_return_one_receipt(db, monkeypatch):
    path = interest_path(db)
    barrier = Barrier(2, timeout=5)
    lock_opportunity = opportunity_interests._lock_opportunity

    def synchronize(*args, **kwargs):
        status = lock_opportunity(*args, **kwargs)
        barrier.wait()
        return status

    monkeypatch.setattr(opportunity_interests, "_lock_opportunity", synchronize)
    with TestClient(app) as first, TestClient(app) as second:
        first_headers, second_headers = sign_in(first), sign_in(second)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = (
                pool.submit(first.post, path, headers=first_headers),
                pool.submit(second.post, path, headers=second_headers),
            )
            results = [call.result(timeout=10) for call in calls]

    assert sorted(result.status_code for result in results) == [200, 201]
    assert results[0].json() == results[1].json()
    assert db.execute("SELECT count(*) FROM opportunity_interests").fetchone() == (1,)
    assert db.execute("""
        SELECT count(*) FROM audit_events WHERE action = 'opportunity_interest_submit'
    """).fetchone() == (1,)


def test_new_submission_waits_for_a_concurrent_close(db, monkeypatch):
    path = interest_path(db)
    request_started = Event()
    lock_opportunity = opportunity_interests._lock_opportunity

    def signal_before_lock(*args, **kwargs):
        request_started.set()
        return lock_opportunity(*args, **kwargs)

    monkeypatch.setattr(opportunity_interests, "_lock_opportunity", signal_before_lock)
    with TestClient(app) as ravi, ThreadPoolExecutor(max_workers=1) as pool:
        headers = sign_in(ravi)
        with db.transaction():
            db.execute("UPDATE opportunities SET status = 'closed' WHERE slug = 'cb-demo-usage-dashboard'")
            request = pool.submit(ravi.post, path, headers=headers)
            assert request_started.wait(timeout=5)
        response = request.result(timeout=10)
    assert response.status_code == 409, response.text
    assert db.execute("SELECT count(*) FROM opportunity_interests").fetchone() == (0,)


def test_review_is_scoped_to_assigned_project_and_correct_opportunity(db):
    path = interest_path(db)
    other_opportunity = interest_path(db, "data-quality-checks")
    db.execute(
        "UPDATE projects SET lead_user_id = %s WHERE slug = 'cb-demo-onboarding-ai'",
        (user_id(db),),
    )
    with TestClient(app) as ravi, TestClient(app) as maya:
        ravi_headers = sign_in(ravi)
        maya_headers = sign_in(maya, SECOND_DEMO_EMAIL)
        assert ravi.get(interest_path(db, "onboarding-checklist")).json() == {"items": []}
        receipt = submit(ravi, path, ravi_headers)
        denied = ravi.get(path)
        missing = maya.get("/api/v1/opportunities/2147483647/interests")
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json() == {"detail": "Opportunity unavailable"}
        denied_review = review(ravi, path, receipt["id"], ravi_headers)
        assert denied_review.status_code == 404
        assert denied_review.json() == denied.json()
        wrong_opportunity = review(maya, other_opportunity, receipt["id"], maya_headers)
        assert wrong_opportunity.status_code == 404

        response = maya.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["items"] == [{**receipt, "employee_name": "Ravi"}]
        assert maya.get(MY_INTERESTS).json() == {"items": []}
        assert maya.get(other_opportunity).json() == {"items": []}
        invalid = maya.patch(f"{path}/{receipt['id']}", json={"status": "submitted"}, headers=maya_headers)
        assert invalid.status_code == 422


def test_review_after_close_is_retry_safe_and_moves_to_top_of_personal_history(db):
    path = interest_path(db)
    with TestClient(app) as ravi, TestClient(app) as maya:
        ravi_headers = sign_in(ravi)
        maya_headers = sign_in(maya, SECOND_DEMO_EMAIL)
        first = submit(ravi, path, ravi_headers)
        later = submit(ravi, interest_path(db, "data-quality-checks"), ravi_headers)
        assert [item["id"] for item in ravi.get(MY_INTERESTS).json()["items"]] == [later["id"], first["id"]]
        db.execute("UPDATE opportunities SET status = 'closed' WHERE id = %s", (first["opportunity_id"],))

        response = review(maya, path, first["id"], maya_headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        marked = response.json()
        assert marked["status"] == "reviewed"
        assert marked["reviewed_at"] is not None
        assert marked["created_at"] == first["created_at"]
        assert review(maya, path, first["id"], maya_headers).json() == marked
        assert ravi.post(path, headers=ravi_headers).json() == {
            key: value for key, value in marked.items() if key != "employee_name"
        }
        first_item, second_item = ravi.get(MY_INTERESTS).json()["items"]
        assert (first_item["id"], second_item["id"]) == (first["id"], later["id"])
        assert first_item["reviewed_at"] == marked["reviewed_at"]
        assert first_item["opportunity_status"] == "closed"
        assert "employee_name" not in first_item

    maya_id = user_id(db, SECOND_DEMO_EMAIL)
    assert db.execute(
        "SELECT reviewed_by_user_id FROM opportunity_interests WHERE id = %s", (first["id"],)
    ).fetchone() == (maya_id,)
    assert db.execute("""
        SELECT actor_user_id, resource_id
        FROM audit_events WHERE action = 'opportunity_interest_review'
    """).fetchall() == [(maya_id, str(first["id"]))]


def test_personal_history_hides_restricted_interest_when_project_access_ends(db):
    path = interest_path(db, "risk-review")
    employee_id = user_id(db)
    project_id = db.execute("SELECT id FROM projects WHERE slug = 'cb-demo-risk-planning'").fetchone()[0]
    membership = (project_id, employee_id)
    with TestClient(app) as ravi:
        headers = sign_in(ravi)
        denied = ravi.post(path, headers=headers)
        assert denied.status_code == 404
        assert denied.json() == {"detail": "Opportunity unavailable"}
        db.execute("INSERT INTO project_memberships (project_id, user_id) VALUES (%s, %s)", membership)
        receipt = submit(ravi, path, headers)
        assert ravi.get(MY_INTERESTS).json()["items"][0]["id"] == receipt["id"]

        db.execute("DELETE FROM project_memberships WHERE project_id = %s AND user_id = %s", membership)
        assert ravi.get(MY_INTERESTS).json() == {"items": []}
        assert ravi.post(path, headers=headers).status_code == 404
        assert db.execute("SELECT count(*) FROM opportunity_interests").fetchone() == (1,)

        db.execute("INSERT INTO project_memberships (project_id, user_id) VALUES (%s, %s)", membership)
        assert ravi.post(path, headers=headers).json() == receipt
