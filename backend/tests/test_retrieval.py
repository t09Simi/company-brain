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
    assert [hit["text"] for hit in maya_hits] == [
        "Finance passage two.",
        "Finance passage one.",
    ]
    assert [hit["text"] for hit in ravi_hits] == [
        "Company passage two.",
        "Company passage one.",
    ]

def test_retrieval_applies_project_visibility_before_limit(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()

    maya_id, = db.execute(
        "SELECT id FROM users WHERE email = %s", (SECOND_DEMO_EMAIL,)
    ).fetchone()
    ravi_id, = db.execute(
        "SELECT id FROM users WHERE email = %s", (DEMO_EMAIL,)
    ).fetchone()

    def insert_document_with_chunk(project_slug, text, embedding):
        document_id, = db.execute(
            """
            INSERT INTO documents
                (title, classification, status, uploaded_by, project_id)
            SELECT %s, 'company', 'ready', %s, p.id
            FROM projects AS p
            WHERE p.slug = %s
            RETURNING id
            """,
            (text, maya_id, project_slug),
        ).fetchone()

        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, 1, %s, %s, %s::vector)
            """,
            (
                document_id,
                text,
                Jsonb([{"page_number": 1, "start": 0, "end": len(text)}]),
                json.dumps(embedding),
            ),
        )
        return document_id

    query_embedding = fixed_vector(1.0, 0.0)
    private_document_id = insert_document_with_chunk(
        "cb-demo-risk-planning",
        "Risk planning passage.",
        query_embedding,
    )
    visible_document_id = insert_document_with_chunk(
        "cb-demo-onboarding-ai",
        "Onboarding passage.",
        fixed_vector(1.0, 1.0),
    )

    maya_hits = retrieve_chunks(
        viewer_id=maya_id, query_embedding=query_embedding, limit=1
    )
    ravi_hits = retrieve_chunks(
        viewer_id=ravi_id, query_embedding=query_embedding, limit=1
    )

    assert [hit["document_id"] for hit in maya_hits] == [private_document_id]
    assert [hit["document_id"] for hit in ravi_hits] == [visible_document_id]

def test_retrieval_filters_requested_project_before_limit(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()

    (ravi_id,) = db.execute(
        "SELECT id FROM users WHERE email = %s",
        (DEMO_EMAIL,),
    ).fetchone()
    project_ids = dict(db.execute("SELECT slug, id FROM projects").fetchall())
    requested_project_id = project_ids["cb-demo-onboarding-ai"]
    other_project_id = project_ids["cb-demo-service-health"]

    def insert_document_with_chunk(project_id, excerpt, embedding):
        (document_id,) = db.execute(
            """
            INSERT INTO documents
                (title, classification, status, uploaded_by, project_id)
            VALUES (%s, 'company', 'ready', %s, %s)
            RETURNING id
            """,
            (excerpt, ravi_id, project_id),
        ).fetchone()
        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, 1, %s, %s, %s::vector)
            """,
            (
                document_id,
                excerpt,
                Jsonb([{"page_number": 1, "start": 0, "end": len(excerpt)}]),
                json.dumps(embedding),
            ),
        )
        return document_id

    query_embedding = fixed_vector(1.0, 0.0)
    requested_document_id = insert_document_with_chunk(
        requested_project_id,
        "Onboarding passage.",
        fixed_vector(1.0, 0.1),
    )
    other_document_id = insert_document_with_chunk(
        other_project_id,
        "Service health passage.",
        query_embedding,
    )

    unscoped_hits = retrieve_chunks(
        viewer_id=ravi_id,
        query_embedding=query_embedding,
        limit=1,
    )
    assert [hit["document_id"] for hit in unscoped_hits] == [other_document_id]

    scoped_hits = retrieve_chunks(
        viewer_id=ravi_id,
        query_embedding=query_embedding,
        limit=1,
        project_id=requested_project_id,
    )
    assert [hit["document_id"] for hit in scoped_hits] == [requested_document_id]