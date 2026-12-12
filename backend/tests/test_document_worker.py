import os
from pathlib import Path

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import UniqueViolation

from app.document_worker import process_next_document, save_extraction
from app.pdf_chunking import build_chunks
from app.pdf_extraction import extract_pdf_pages


@pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)
def test_worker_rolls_back_partial_extraction_and_can_retry(migration_schema):
    db = migration_schema
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Read the onboarding guide.")
        pdf.new_page()
        pdf_bytes = pdf.tobytes()

    user_id, = db.execute(
        """
        INSERT INTO users (email, display_name, password_hash)
        VALUES ('worker-test@example.test', 'Worker Test', 'test-hash')
        RETURNING id
        """
    ).fetchone()
    document_id, = db.execute(
        """
        INSERT INTO documents (title, classification, uploaded_by, pdf_bytes)
        VALUES ('Worker test', 'company', %s, %s)
        RETURNING id
        """,
        (user_id, pdf_bytes),
    ).fetchone()

    pages = extract_pdf_pages(pdf_bytes)
    chunks = build_chunks(pages)

    with pytest.raises(UniqueViolation):
        save_extraction(document_id, pages, [chunks[0], chunks[0]])

    assert db.execute("SELECT status FROM documents").fetchone() == ("pending",)
    assert db.execute("SELECT count(*) FROM document_pages").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM document_chunks").fetchone() == (0,)

    assert process_next_document() is True
    assert process_next_document() is False
    assert db.execute("SELECT status FROM documents").fetchone() == ("extracted",)
    assert db.execute(
        "SELECT page_number, has_extractable_text FROM document_pages ORDER BY page_number"
    ).fetchall() == [(1, True), (2, False)]
    assert db.execute("SELECT ordinal, text FROM document_chunks").fetchall() == [
        (1, "Read the onboarding guide."),
    ]