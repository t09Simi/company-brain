import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.embeddings import EmbeddingError, embed_texts
from app.db import connect_database
from app.embeddings import embed_texts


def index_document(
    document_id: int,
    *,
    embed: Callable[[list[str]], list[list[float]]] = embed_texts,
) -> bool:
    with connect_database() as connection:
        chunks = connection.execute(
            """
            SELECT c.ordinal, c.text
            FROM document_chunks AS c
            JOIN documents AS d ON d.id = c.document_id
            WHERE d.id = %s AND d.status = 'extracted'
            ORDER BY c.ordinal
            """,
            (document_id,),
        ).fetchall()

    if not chunks:
        return False

    vectors = embed([text for _, text in chunks])
    updates = [
        (json.dumps(vector, allow_nan=False), document_id, ordinal)
        for (ordinal, _), vector in zip(chunks, vectors, strict=True)
    ]

    with connect_database() as connection, connection.cursor() as cursor:
        document = cursor.execute(
            """
            SELECT id FROM documents
            WHERE id = %s AND status = 'extracted'
            FOR UPDATE
            """,
            (document_id,),
        ).fetchone()
        if document is None:
            return False

        cursor.executemany(
            """
            UPDATE document_chunks
            SET embedding = %s::vector(1536)
            WHERE document_id = %s AND ordinal = %s
            """,
            updates,
        )
        if cursor.rowcount != len(updates):
            raise RuntimeError("Document chunks changed during indexing.")

        cursor.execute(
            """
            UPDATE documents
            SET status = 'ready', failure_reason = NULL,
            index_failures = 0, index_retry_at = NULL
            WHERE id = %s
            """,
            (document_id,),
        )

    return True

MAX_INDEX_FAILURES = 3
DEFAULT_RETRY_DELAY = timedelta(seconds=30)


def _retry_delay(error: Exception) -> timedelta | None:
    if isinstance(error, httpx.TransportError):
        return DEFAULT_RETRY_DELAY
    if not isinstance(error, httpx.HTTPStatusError):
        return None

    response = error.response
    if response.status_code == 429:
        try:
            details = response.json()["error"]
        except (ValueError, KeyError, TypeError):
            return None
        if not isinstance(details, dict):
            return None
        is_rate_limit = (
            details.get("type") == "rate_limit_error"
            or details.get("code") in ("rate_limit_exceeded", "slow_down")
        )
        if not is_rate_limit:
            return None
    elif response.status_code != 408 and response.status_code < 500:
        return None

    retry_after = response.headers.get("Retry-After", "").strip()
    if retry_after.isascii() and retry_after.isdecimal():
        return max(DEFAULT_RETRY_DELAY, timedelta(seconds=int(retry_after)))
    if retry_after:
        try:
            retry_time = parsedate_to_datetime(retry_after)
            if retry_time.tzinfo is not None:
                return max(
                    DEFAULT_RETRY_DELAY,
                    retry_time - datetime.now(timezone.utc),
                )
        except (ValueError, TypeError, OverflowError):
            pass
    return DEFAULT_RETRY_DELAY


def process_next_indexing_document(
    *,
    embed: Callable[[list[str]], list[list[float]]] = embed_texts,
) -> bool:
    with connect_database() as queue:
        queue.autocommit = True
        acquired, = queue.execute(
            "SELECT pg_try_advisory_lock(hashtext('company-brain:document-indexing'))"
        ).fetchone()
        if not acquired:
            return False

        job = queue.execute("""
            SELECT id, index_failures
            FROM documents
            WHERE status = 'extracted'
              AND (index_retry_at IS NULL OR index_retry_at <= CURRENT_TIMESTAMP)
            ORDER BY id
            LIMIT 1
        """).fetchone()
        if job is None:
            return False

        document_id, failures = job
        delay = None
        try:
            if index_document(document_id, embed=embed):
                return True
        except (httpx.HTTPError, EmbeddingError, ValueError) as error:
            delay = _retry_delay(error)

        failures += 1
        if delay is not None and failures < MAX_INDEX_FAILURES:
            queue.execute(
                """
                UPDATE documents
                SET index_failures = %s,
                    index_retry_at = CURRENT_TIMESTAMP + %s,
                    failure_reason = 'indexing_retry'
                WHERE id = %s AND status = 'extracted'
                """,
                (failures, delay, document_id),
            )
        else:
            queue.execute(
                """
                UPDATE documents
                SET status = 'failed',
                    index_failures = %s,
                    index_retry_at = NULL,
                    failure_reason = 'indexing_failed'
                WHERE id = %s AND status = 'extracted'
                """,
                (failures, document_id),
            )
        return True