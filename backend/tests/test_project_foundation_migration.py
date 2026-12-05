import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.errors import ForeignKeyViolation, UniqueViolation


@pytest.fixture
def migration_schema(monkeypatch):
    schema = f"test_cb03_{uuid4().hex}"
    identifier = sql.Identifier(schema)
    with psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ.get("POSTGRES_PORT", "5432"),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,
    ) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            # Use the same isolated schema for this connection and Alembic's connections.
            connection.execute(sql.SQL("SET search_path TO {}").format(identifier))
            monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
            yield connection
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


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
