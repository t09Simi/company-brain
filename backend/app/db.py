import os

import psycopg


def connect_database():
    options = f"{os.environ.get('PGOPTIONS', '')} -c statement_timeout=2000".strip()
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        return psycopg.connect(database_url, connect_timeout=2, options=options)

    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=2,
        options=options,
    )
