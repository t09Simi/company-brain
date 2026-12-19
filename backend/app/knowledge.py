import os
from functools import partial
from typing import Annotated

import httpx
import psycopg
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app import answers
from app.answer_provider import generate_answer
from app.access import project_is_visible
from app.auth import SESSION_COOKIE, require_current_user, require_session_write
from app.embeddings import EmbeddingError, embed_texts


router = APIRouter()
ANSWER_CHUNK_LIMIT = 5


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    question: Annotated[str, Field(min_length=1, max_length=2000)]
    project_id: Annotated[int | None, Field(gt=0, le=2_147_483_647)] = None


@router.post("/knowledge/ask")
def ask(
    request: Request,
    response: Response,
    payload: AskRequest,
    session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> dict[str, object]:
    viewer = require_current_user(session)
    require_session_write(request, session)

    try:
        if payload.project_id is not None and not project_is_visible(
            viewer_id=viewer.id,
            project_id=payload.project_id,
        ):
            raise HTTPException(
                404,
                "Project unavailable",
                headers={"Cache-Control": "no-store"},
            )

        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise HTTPException(503, "Answer service temporarily unavailable.")

        with httpx.Client(
            base_url="https://api.openai.com/v1/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(30.0, connect=5.0),
        ) as client:
            result = answers.answer_question(
                viewer_id=viewer.id,
                question=payload.question,
                project_id=payload.project_id,
                limit=ANSWER_CHUNK_LIMIT,
                embed=embed_texts,
                generate=partial(generate_answer, client=client),
            )
    except (
        EmbeddingError,
        httpx.HTTPError,
        psycopg.OperationalError,
        psycopg.errors.QueryCanceled,
    ) as error:
        raise HTTPException(503, "Answer service temporarily unavailable.") from error

    if result["status"] == "provider_error":
        raise HTTPException(503, "Answer service temporarily unavailable.")

    response.headers["Cache-Control"] = "no-store"
    return result