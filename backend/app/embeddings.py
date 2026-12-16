import os

import httpx
from pydantic import BaseModel, FiniteFloat, StrictInt, ValidationError


EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
BATCH_SIZE = 32


class EmbeddingError(RuntimeError):
    """The embedding adapter is misconfigured or received an invalid response."""


class _EmbeddingItem(BaseModel):
    index: StrictInt
    embedding: list[FiniteFloat]


class _EmbeddingResponse(BaseModel):
    model: str
    data: list[_EmbeddingItem]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Return one embedding per input, in input order."""
    if not texts:
        return []
    if any(not text.strip() for text in texts):
        raise ValueError("Embedding input must contain text.")

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise EmbeddingError("OPENAI_API_KEY is required.")

    embeddings = []
    with httpx.Client(
        base_url="https://api.openai.com/v1/",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=httpx.Timeout(30.0, connect=5.0),
    ) as client:
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            response = client.post(
                "embeddings",
                json={
                    "model": EMBEDDING_MODEL,
                    "dimensions": EMBEDDING_DIMENSIONS,
                    "encoding_format": "float",
                    "input": batch,
                },
            )
            response.raise_for_status()

            try:
                result = _EmbeddingResponse.model_validate_json(response.content)
            except ValidationError:
                raise EmbeddingError("Invalid OpenAI embedding response.") from None

            if result.model != EMBEDDING_MODEL:
                raise EmbeddingError("OpenAI returned an unexpected embedding model.")

            items = sorted(result.data, key=lambda item: item.index)
            if [item.index for item in items] != list(range(len(batch))):
                raise EmbeddingError("OpenAI returned missing or duplicate embeddings.")

            for item in items:
                vector = item.embedding
                if len(vector) != EMBEDDING_DIMENSIONS or not any(vector):
                    raise EmbeddingError("OpenAI returned an invalid embedding vector.")
                embeddings.append(vector)

    return embeddings