import os

import psycopg


def connect_database():
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=2,
        options=f"{os.environ.get('PGOPTIONS', '')} -c statement_timeout=2000".strip(),
    )
