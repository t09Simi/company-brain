import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql


@pytest.fixture
def migration_schema(monkeypatch):
    schema = f"test_company_brain_{uuid4().hex}"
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
            connection.execute(sql.SQL("SET search_path TO {}").format(identifier))
            monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
            yield connection
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))