from collections.abc import Callable

from app.retrieval import retrieve_chunks
from app.access import all_documents_visible
from app.answer_provider import AnswerProviderError

MAX_SOURCE_DISTANCE = 0.30

def answer_question(
    *,
    viewer_id: int,
    question: str,
    limit: int,
    project_id: int | None = None,
    embed: Callable[[list[str]], list[list[float]]],
    generate: Callable[..., dict[str, object]],
) -> dict[str, object]:
    (query_embedding,) = embed([question])
    chunks = retrieve_chunks(
        viewer_id=viewer_id,
        query_embedding=query_embedding,
        limit=limit,
        project_id=project_id,
    )
    chunks = [
        chunk for chunk in chunks
        if chunk["distance"] <= MAX_SOURCE_DISTANCE
    ]

    if not chunks:
        return {
            "status": "insufficient_evidence",
            "answer": None,
            "citations": [],
        }

    chunks_by_source_id = {
        f"S{index}": chunk
        for index, chunk in enumerate(chunks, start=1)
    }
    sources = [
        {"source_id": source_id, "text": chunk["text"]}
        for source_id, chunk in chunks_by_source_id.items()
    ]
    context_document_ids = {chunk["document_id"] for chunk in chunks}
    try:
        generated = generate(question=question, sources=sources)
    except AnswerProviderError:
        return {
            "status": "provider_error",
            "answer": None,
            "citations": [],
        }
    citations = generated.get("citations")

    if (
        not isinstance(citations, list)
        or not citations
        or any(
            not isinstance(citation, str) or citation not in chunks_by_source_id
            for citation in citations
        )
    ):
        return {
            "status": "invalid_provider_response",
            "answer": None,
            "citations": [],
        }
    
    if not all_documents_visible(
        viewer_id=viewer_id,
        document_ids=context_document_ids,
    ):
        return {
            "status": "access_revoked",
            "answer": None,
            "citations": [],
        }

    cited_chunks = [chunks_by_source_id[source_id] for source_id in citations]
    return {
        "status": "answered",
        "answer": generated["answer"],
        "citations": [
            {"document_id": chunk["document_id"], "ordinal": chunk["ordinal"]}
            for chunk in cited_chunks
        ],
    }


    
    