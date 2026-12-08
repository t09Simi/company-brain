import os
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

@pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)
def test_project_foundation_migration(migration_schema):
    connection = migration_schema
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0001_project_foundation")

    insert_user = """
        INSERT INTO users (email, display_name, password_hash)
        VALUES ('lead@example.test', 'Project Lead', 'test-hash') RETURNING id
    """
    lead_id, = connection.execute(insert_user).fetchone()
    team_id, = connection.execute("INSERT INTO teams (name) VALUES ('Demo') RETURNING id").fetchone()

    insert_project = """
        INSERT INTO projects (team_id, lead_user_id, slug, name, description, vertical,
                              status, visibility)
        VALUES (%s, %s, %s, 'Demo', 'Demo project', 'Engineering', 'active', 'company')
        RETURNING id
    """
    with connection.transaction():
        project_id, = connection.execute(insert_project, (team_id, lead_id, "demo")).fetchone()
        connection.execute(
            "INSERT INTO project_memberships (project_id, user_id) VALUES (%s, %s)",
            (project_id, lead_id),
        )

    with pytest.raises(UniqueViolation, match="uq_users_email"):
        connection.execute(insert_user)

    with pytest.raises(ForeignKeyViolation, match="fk_projects_team_id"):
        connection.execute(insert_project, (-1, lead_id, "missing-team"))

    with pytest.raises(ForeignKeyViolation, match="fk_projects_lead_membership"):
        with connection.transaction():
            connection.execute(insert_project, (team_id, lead_id, "missing-membership"))

    command.downgrade(config, "base")
    assert connection.execute("SELECT to_regclass('projects')").fetchone() == (None,)
    command.upgrade(config, "0001_project_foundation")
    assert connection.execute("SELECT to_regclass('projects')").fetchone() == ("projects",)

@pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)
def test_user_sessions_migration(migration_schema):
    connection = migration_schema
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0001_project_foundation")
    user_id, = connection.execute(
        """
        INSERT INTO users (email, display_name, password_hash)
        VALUES ('ravi@example.test', 'Ravi', 'test-hash') RETURNING id
        """
    ).fetchone()

    command.upgrade(config, "0002_user_sessions")
    insert_session = """
        INSERT INTO sessions (token_digest, user_id) VALUES (%s, %s)
        RETURNING last_seen_at, expires_at, revoked_at
    """
    laptop_digest = b"a" * 32
    phone_digest = b"b" * 32
    last_seen, expires, revoked = connection.execute(
        insert_session, (laptop_digest, user_id)
    ).fetchone()
    connection.execute(insert_session, (phone_digest, user_id))
    assert last_seen.utcoffset() is not None
    assert expires - last_seen == timedelta(hours=24)
    assert revoked is None

    with pytest.raises(UniqueViolation, match="pk_sessions"):
        connection.execute(insert_session, (laptop_digest, user_id))
    with pytest.raises(ForeignKeyViolation, match="fk_sessions_user_id"):
        connection.execute(insert_session, (b"c" * 32, -1))
    with pytest.raises(CheckViolation, match="ck_sessions_token_digest_length"):
        connection.execute(insert_session, (b"too-short", user_id))

    connection.execute(
        "UPDATE sessions SET revoked_at = CURRENT_TIMESTAMP WHERE token_digest = %s",
        (phone_digest,),
    )
    assert connection.execute(
        "SELECT token_digest FROM sessions WHERE user_id = %s AND revoked_at IS NULL",
        (user_id,),
    ).fetchall() == [(laptop_digest,)]

    command.downgrade(config, "0001_project_foundation")
    assert connection.execute("SELECT to_regclass('sessions')").fetchone() == (None,)
    assert connection.execute("SELECT id FROM users").fetchone() == (user_id,)
