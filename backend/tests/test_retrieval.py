import json
import os

import pytest
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from app.retrieval import retrieve_chunks
from app.seed_demo import DEMO_EMAIL, SECOND_DEMO_EMAIL, main as seed_demo


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


def fixed_vector(first, second):
    return [first, second] + [0.0] * 1534


def test_retrieval_ranks_only_ready_chunks_the_viewer_can_read(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()

    maya_id, = db.execute(
        "SELECT id FROM users WHERE email = %s", (SECOND_DEMO_EMAIL,)
    ).fetchone()
    ravi_id, = db.execute(
        "SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)
    ).fetchone()

    def insert_document(title, classification, status):
        document_id, = db.execute(
            """
            INSERT INTO documents (title, classification, status, uploaded_by)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (title, classification, status, maya_id),
        ).fetchone()
        return document_id

    company_id = insert_document("Company guide", "company", "ready")
    finance_id = insert_document("Finance guide", "restricted", "ready")
    extracted_id = insert_document("Unpublished guide", "company", "extracted")

    db.execute(
        """
        INSERT INTO document_group_grants (document_id, group_id)
        SELECT %s, id FROM access_groups WHERE name = 'Finance'
        """,
        (finance_id,),
    )

    query_embedding = fixed_vector(1.0, 0.0)
    chunks = [
        (company_id, 1, "Company passage one.", fixed_vector(1.0, 1.0)),
        (company_id, 2, "Company passage two.", fixed_vector(1.0, 0.5)),
        (finance_id, 1, "Finance passage one.", fixed_vector(1.0, 0.3)),
        (finance_id, 2, "Finance passage two.", fixed_vector(1.0, 0.2)),
        (extracted_id, 1, "Unpublished passage.", query_embedding),
    ]

    for document_id, ordinal, text, embedding in chunks:
        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, %s, %s, %s, %s::vector)
            """,
            (
                document_id,
                ordinal,
                text,
                Jsonb([{"page_number": 1, "start": 0, "end": len(text)}]),
                json.dumps(embedding),
            ),
        )

    maya_hits = retrieve_chunks(
        viewer_id=maya_id, query_embedding=query_embedding, limit=2
    )
    ravi_hits = retrieve_chunks(
        viewer_id=ravi_id, query_embedding=query_embedding, limit=2
    )

    assert [(hit["document_id"], hit["ordinal"]) for hit in maya_hits] == [
        (finance_id, 2),
        (finance_id, 1),
    ]
    assert [(hit["document_id"], hit["ordinal"]) for hit in ravi_hits] == [
        (company_id, 2),
        (company_id, 1),
    ]