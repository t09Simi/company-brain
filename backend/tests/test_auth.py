import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import MagicMock

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app import auth
from app.main import app

@pytest.fixture
def auth_database(migration_schema):
    connection = migration_schema
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    connection.execute(
        "INSERT INTO users (email, display_name, password_hash) VALUES (%s, %s, %s)",
        ("ravi@example.test", "Ravi", auth.password_hasher.hash("test password")),
    )
    return connection

def test_login_does_not_set_cookie_after_commit_failure(monkeypatch):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.__exit__.side_effect = psycopg.OperationalError("commit failed")
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"id": 1, "password_hash": auth.password_hasher.hash("test password")}
    cursor.rowcount = 1
    monkeypatch.setattr(auth, "connect_database", lambda: connection)

    with TestClient(app) as client:
        response = client.post("/auth/login", json={"email": "ravi@example.test", "password": "test password"})

    assert cursor.execute.call_count == 2
    assert response.status_code == 503
    assert "set-cookie" not in response.headers


@pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)

def test_login_and_session_resolution(migration_schema):
    connection = auth_database
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    credentials = {"email": " Ravi@Example.test ", "password": "test password"}

    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/me").status_code == 401
        cross_origin = client.post("/auth/login", json=credentials, headers={"Origin": "https://other.example"})
        assert cross_origin.status_code == 403

        wrong = client.post("/auth/login", json={**credentials, "password": "wrong"})
        unknown = client.post("/auth/login", json={**credentials, "email": "unknown@example.test"})
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()
        assert "set-cookie" not in wrong.headers

        login = client.post("/auth/login", json=credentials, headers={"Origin": "https://testserver"})
        assert login.status_code == 204
        cookie = login.headers["set-cookie"]
        assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax"))
        token = login.cookies[auth.SESSION_COOKIE]
        assert connection.execute("SELECT token_digest FROM sessions").fetchone() == (
            sha256(token.encode()).digest(),
        )
        profile = client.get("/me")
        assert profile.status_code == 200
        assert profile.json() == {
            "id": 1, "email": "ravi@example.test", "display_name": "Ravi", "role": "employee"
        }

        connection.execute("UPDATE users SET is_active = false")
        assert client.get("/me").status_code == 401
        inactive = client.post("/auth/login", json=credentials)
        assert inactive.status_code == 401
        assert inactive.json() == wrong.json()
        assert "set-cookie" not in inactive.headers
        connection.execute("UPDATE users SET is_active = true")

        connection.execute("UPDATE sessions SET last_seen_at = now() - INTERVAL '15 minutes'")
        assert client.get("/me").status_code == 401
        connection.execute("UPDATE sessions SET last_seen_at = now(), expires_at = now()")
        assert client.get("/me").status_code == 401
        connection.execute("UPDATE sessions SET expires_at = now() + INTERVAL '1 hour', revoked_at = now()")
        assert client.get("/me").status_code == 401


@pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)
def test_activity_and_logout_are_bound_to_one_session(auth_database):
    connection = auth_database
    credentials = {"email": "ravi@example.test", "password": "test password"}
    with (
        TestClient(app, base_url="https://testserver") as laptop,
        TestClient(app, base_url="https://testserver") as phone,
    ):
        assert laptop.post("/auth/activity").status_code == 401
        assert laptop.post("/auth/login", json=credentials).status_code == 204
        assert phone.post("/auth/login", json=credentials).status_code == 204
        laptop_key = sha256(laptop.cookies[auth.SESSION_COOKIE].encode()).digest()
        phone_key = sha256(phone.cookies[auth.SESSION_COOKIE].encode()).digest()
        laptop_headers = {auth.CSRF_HEADER: laptop.get("/me").headers[auth.CSRF_HEADER]}
        phone_headers = {auth.CSRF_HEADER: phone.get("/me").headers[auth.CSRF_HEADER]}
        assert phone_headers != laptop_headers

        previous_activity, expires = connection.execute(
            """
            UPDATE sessions SET last_seen_at = now() - INTERVAL '2 minutes'
            WHERE token_digest = %s RETURNING last_seen_at, expires_at
            """,
            (laptop_key,),
        ).fetchone()
        select_session = "SELECT last_seen_at, expires_at FROM sessions WHERE token_digest = %s"
        assert laptop.get("/me").status_code == 200
        assert laptop.post("/auth/activity").status_code == 403
        assert laptop.post("/auth/activity", headers=phone_headers).status_code == 403
        assert laptop.post(
            "/auth/activity", headers={**laptop_headers, "Origin": "https://other.example"}
        ).status_code == 403
        assert connection.execute(select_session, (laptop_key,)).fetchone() == (previous_activity, expires)

        assert laptop.post("/auth/activity", headers=laptop_headers).status_code == 204
        refreshed, new_expiry = connection.execute(select_session, (laptop_key,)).fetchone()
        assert refreshed > previous_activity
        assert new_expiry == expires
        assert laptop.post("/auth/activity", headers=laptop_headers).status_code == 204
        assert connection.execute(select_session, (laptop_key,)).fetchone() == (refreshed, expires)

        assert phone.post("/auth/logout", headers=laptop_headers).status_code == 403
        assert phone.get("/me").status_code == 200
        logout = phone.post("/auth/logout", headers=phone_headers)
        assert logout.status_code == 204
        assert "Max-Age=0" in logout.headers["set-cookie"]
        assert auth.SESSION_COOKIE not in phone.cookies
        assert phone.get("/me").status_code == 401
        assert laptop.get("/me").status_code == 200
        assert connection.execute(
            "SELECT revoked_at IS NOT NULL FROM sessions WHERE token_digest = %s", (phone_key,)
        ).fetchone() == (True,)

        idle_since, = connection.execute(
            """
            UPDATE sessions SET last_seen_at = now() - INTERVAL '15 minutes'
            WHERE token_digest = %s RETURNING last_seen_at
            """,
            (laptop_key,),
        ).fetchone()
        assert laptop.post("/auth/activity", headers=laptop_headers).status_code == 401
        assert connection.execute(select_session, (laptop_key,)).fetchone() == (idle_since, expires)