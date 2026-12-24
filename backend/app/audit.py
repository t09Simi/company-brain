import logging
from typing import Literal
from uuid import uuid4

import psycopg

from app.db import connect_database


logger = logging.getLogger(__name__)

def record_interest_transition(
    cursor, *, actor_user_id: int, interest_id: int, action: Literal["submit", "review"]
) -> None:
    cursor.execute(
        """
        INSERT INTO audit_events (actor_user_id, action, resource_id, outcome, request_id)
        VALUES (%s, %s, %s, 'success', %s)
        """,
        (actor_user_id, f"opportunity_interest_{action}", str(interest_id), uuid4()),
    )

def record_access_unavailable(
    *, actor_user_id: int, action: str, resource_id: str
) -> str:
    request_id = uuid4()

    try:
        with connect_database() as connection:
            connection.execute(
                """
                INSERT INTO audit_events
                    (actor_user_id, action, resource_id, outcome, request_id)
                VALUES (%s, %s, %s, 'unavailable', %s)
                """,
                (actor_user_id, action, resource_id, request_id),
            )
    except psycopg.Error as exc:
        logger.error(
            "Audit write failed: request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )

    return str(request_id)