import logging
from dataclasses import asdict
from time import sleep
import os

import psycopg
from psycopg.types.json import Jsonb

from app.db import connect_database
from app.pdf_chunking import PdfChunk, build_chunks
from app.pdf_extraction import ExtractedPage, extract_pdf_pages
from app.indexing import process_next_indexing_document

logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 2


def save_extraction(
    document_id: int,
    pages: list[ExtractedPage],
    chunks: list[PdfChunk],
) -> bool:
    page_rows = [
        (document_id, page.page_number, bool(page.text))
        for page in pages
    ]
    chunk_rows = [
        (
            document_id,
            chunk.ordinal,
            chunk.text,
            Jsonb([asdict(span) for span in chunk.page_spans]),
        )
        for chunk in chunks
    ]

    with connect_database() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE documents
            SET status = 'extracted', failure_reason = NULL
            WHERE id = %s AND status = 'pending'
            RETURNING id
            """,
            (document_id,),
        )
        if cursor.fetchone() is None:
            return False

        cursor.executemany(
            """
            INSERT INTO document_pages (document_id, page_number, has_extractable_text)
            VALUES (%s, %s, %s)
            """,
            page_rows,
        )
        cursor.executemany(
            """
            INSERT INTO document_chunks (document_id, ordinal, text, page_spans)
            VALUES (%s, %s, %s, %s)
            """,
            chunk_rows,
        )

    return True


def _mark_failed(document_id: int, reason: str) -> None:
    with connect_database() as connection:
        changed = connection.execute(
            """
            UPDATE documents
            SET status = 'failed', failure_reason = %s
            WHERE id = %s AND status = 'pending'
            """,
            (reason, document_id),
        ).rowcount
    if changed:
        logger.warning("Document %s failed (%s)", document_id, reason)


def process_next_document() -> bool:
    with connect_database() as connection:
        pending = connection.execute(
            """
            SELECT id, pdf_bytes
            FROM documents
            WHERE status = 'pending'
            ORDER BY id
            LIMIT 1
            """
        ).fetchone()

    if pending is None:
        return False

    document_id, pdf_bytes = pending
    if not pdf_bytes:
        _mark_failed(document_id, "missing_pdf")
        return True

    try:
        pages = extract_pdf_pages(pdf_bytes)
        chunks = build_chunks(pages)
    except Exception as exc:
        logger.error("Could not extract document %s (%s)", document_id, type(exc).__name__)
        _mark_failed(document_id, "extraction_error")
        return True

    if not chunks:
        _mark_failed(document_id, "no_extractable_text")
        return True

    try:
        if save_extraction(document_id, pages, chunks):
            logger.info("Document %s extracted (%s chunks)", document_id, len(chunks))
    except (psycopg.DataError, psycopg.IntegrityError):
        _mark_failed(document_id, "storage_error")

    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    indexing_enabled = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    logger.info("Document worker started; indexing enabled: %s", indexing_enabled)

    while True:
        try:
            extracted = process_next_document()
            indexed = indexing_enabled and process_next_indexing_document()
            if extracted or indexed:
                continue
        except psycopg.Error as exc:
            logger.error("Database operation failed (%s). Retrying.", type(exc).__name__)

        sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()