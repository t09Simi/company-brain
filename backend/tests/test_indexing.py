import os

import httpx
import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import CheckViolation
from psycopg.types.json import Jsonb

from app.indexing import process_next_indexing_document, index_document
from app.retrieval import retrieve_chunks


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


def test_indexing_publishes_only_after_commit(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")

    user_id, = db.execute(
        """
        INSERT INTO users (email, display_name, password_hash)
        VALUES ('indexing@example.test', 'Indexing Test', 'test-hash')
        RETURNING id
        """
    ).fetchone()
    document_id, = db.execute(
        """
        INSERT INTO documents (title, classification, uploaded_by, status)
        VALUES ('Indexing test', 'company', %s, 'extracted')
        RETURNING id
        """,
        (user_id,),
    ).fetchone()

    texts = ["Read the onboarding guide.", "Request a laptop."]
    for ordinal, text in enumerate(texts, start=1):
        db.execute(
            """
            INSERT INTO document_chunks (document_id, ordinal, text, page_spans)
            VALUES (%s, %s, %s, %s)
            """,
            (
                document_id,
                ordinal,
                text,
                Jsonb([{"page_number": 1, "start": 0, "end": len(text)}]),
            ),
        )

    first_vector = [1.0, 0.0] + [0.0] * 1534
    second_vector = [0.0, 1.0] + [0.0] * 1534

    def timed_out(inputs):
        assert inputs == texts
        raise httpx.ReadTimeout("Simulated provider timeout")

    def fixed_embeddings(inputs):
        assert inputs == texts
        return [first_vector, second_vector]

    def persisted_state():
        return db.execute(
            """
            SELECT d.status, count(c.ordinal), count(c.embedding)
            FROM documents AS d
            JOIN document_chunks AS c ON c.document_id = d.id
            WHERE d.id = %s
            GROUP BY d.id, d.status
            """,
            (document_id,),
        ).fetchone()

    with pytest.raises(httpx.ReadTimeout):
        index_document(document_id, embed=timed_out)
    assert persisted_state() == ("extracted", 2, 0)

    db.execute("""
        CREATE FUNCTION reject_index_commit() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Simulated indexing commit failure'
                USING ERRCODE = '23514';
        END;
        $$
    """)
    db.execute("""
        CREATE CONSTRAINT TRIGGER reject_index_commit
        AFTER UPDATE ON documents
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW WHEN (NEW.status = 'ready')
        EXECUTE FUNCTION reject_index_commit()
    """)

    with pytest.raises(CheckViolation, match="Simulated indexing commit failure"):
        index_document(document_id, embed=fixed_embeddings)
    assert persisted_state() == ("extracted", 2, 0)

    db.execute("DROP TRIGGER reject_index_commit ON documents")
    assert process_next_indexing_document(embed=timed_out) is True
    assert persisted_state() == ("extracted", 2, 0)

    assert db.execute(
        "SELECT index_failures, index_retry_at IS NOT NULL FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone() == (1, True)

    assert process_next_indexing_document(embed=fixed_embeddings) is False

    db.execute(
        "UPDATE documents SET index_retry_at = CURRENT_TIMESTAMP WHERE id = %s",
        (document_id,),
    )
    assert process_next_indexing_document(embed=fixed_embeddings) is True
    assert persisted_state() == ("ready", 2, 2)

    hits = retrieve_chunks(
        viewer_id=user_id, query_embedding=second_vector, limit=2
    )
    assert [hit["ordinal"] for hit in hits] == [2, 1]