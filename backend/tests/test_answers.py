import pytest

from app import answers
from app.answer_provider import AnswerProviderError

@pytest.mark.parametrize(
    ("extra_citations", "expected_status"),
    [
        pytest.param([], "answered", id="valid-citation"),
        pytest.param(
            ["S99"], "invalid_provider_response", id="valid-and-invented-citations"
        ),
    ],
)
def test_answer_question_validates_citations(
    monkeypatch, extra_citations, expected_status
):
    def retrieve_one_chunk(*, viewer_id, query_embedding, limit, project_id=None):
        return [
            {
                "document_id": 42,
                "ordinal": 1,
                "text": "Onboarding starts on Monday.",
                "distance": 0.10
            }
        ]

    monkeypatch.setattr(answers, "retrieve_chunks", retrieve_one_chunk)
    monkeypatch.setattr(answers, "all_documents_visible", lambda **kwargs: True)

    answer_text = "Onboarding starts on Monday."

    def generate(*, question, sources):
        source_id = sources[0]["source_id"]
        return {
            "answer": answer_text,
            "citations": [source_id, *extra_citations],
        }

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=1,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result["status"] == expected_status
    if expected_status == "answered":
        assert result["answer"] == answer_text
    else:
        assert result["answer"] is None
        assert result["citations"] == []

def test_answer_question_returns_insufficient_evidence_without_calling_provider(
    monkeypatch,
):
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: [])

    def generate(*, question, sources):
        raise AssertionError("generate was called without authorized evidence")

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=1,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "insufficient_evidence",
        "answer": None,
        "citations": [],
    }

def test_answer_question_returns_provider_error_when_generation_fails(monkeypatch):
    excerpt = "Onboarding starts on Monday."

    def retrieve_one_chunk(*, viewer_id, query_embedding, limit, project_id=None):
        return [{"document_id": 42, "ordinal": 1, "text": excerpt, "distance": 0.10}]

    monkeypatch.setattr(answers, "retrieve_chunks", retrieve_one_chunk)

    def generate(*, question, sources):
        (source,) = sources
        assert source["text"] == excerpt
        raise AnswerProviderError("simulated upstream timeout")

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=1,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "provider_error",
        "answer": None,
        "citations": [],
    }

def test_relevance_cutoff_returns_insufficient_evidence_for_weak_matches(monkeypatch):
    weak_chunk = {
        "document_id": 43,
        "ordinal": 1,
        "text": "The cafeteria closes at 5 p.m.",
        "distance": 0.80,
    }
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: [weak_chunk])

    def generate(*, question, sources):
        raise AssertionError("Generation ran with only weak matches")

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=1,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "insufficient_evidence",
        "answer": None,
        "citations": [],
    }


def test_relevance_cutoff_keeps_qualifying_excerpts_in_rank_order(monkeypatch):
    strong_excerpt = "Onboarding starts on Monday."
    boundary_excerpt = "The first onboarding session starts at 9 a.m."
    chunks = [
        {"document_id": 41, "ordinal": 1, "text": strong_excerpt, "distance": 0.10},
        {"document_id": 42, "ordinal": 1, "text": boundary_excerpt, "distance": 0.30},
        {
            "document_id": 43,
            "ordinal": 1,
            "text": "The cafeteria closes at 5 p.m.",
            "distance": 0.80,
        },
    ]
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: chunks)

    sent_excerpts = []
    checked_document_ids = []

    def generate(*, question, sources):
        sent_excerpts.extend(source["text"] for source in sources)
        return {
            "answer": "Onboarding starts on Monday.",
            "citations": [sources[0]["source_id"]],
        }

    def check_visibility(*, viewer_id, document_ids):
        checked_document_ids.append(document_ids)
        return True

    monkeypatch.setattr(answers, "all_documents_visible", check_visibility)

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=3,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert sent_excerpts == [strong_excerpt, boundary_excerpt]
    assert checked_document_ids == [{41, 42}]
    assert result["status"] == "answered"

def test_answer_question_resolves_citations_in_provider_order(monkeypatch):
    chunks = [
        {
            "document_id": 41,
            "ordinal": 2,
            "text": "Onboarding starts on Monday.",
            "distance": 0.10,
        },
        {
            "document_id": 72,
            "ordinal": 7,
            "text": "The first session starts at 9 a.m.",
            "distance": 0.20,
        },
    ]
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: chunks)
    monkeypatch.setattr(answers, "all_documents_visible", lambda **kwargs: True)

    answer_text = "The first session is at 9 a.m. Onboarding starts on Monday."

    def generate(*, question, sources):
        first_source, second_source = sources
        return {
            "answer": answer_text,
            "citations": [second_source["source_id"], first_source["source_id"]],
        }

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=2,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "answered",
        "answer": answer_text,
        "citations": [
            {"document_id": 72, "ordinal": 7},
            {"document_id": 41, "ordinal": 2},
        ],
    }

def test_answer_question_rejects_empty_citations(monkeypatch):
    excerpt = "Onboarding starts on Monday."
    chunk = {
        "document_id": 42,
        "ordinal": 1,
        "text": excerpt,
        "distance": 0.10,
    }
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: [chunk])
    monkeypatch.setattr(answers, "all_documents_visible", lambda **kwargs: True)

    def generate(*, question, sources):
        (source,) = sources
        assert source["text"] == excerpt
        return {"answer": "Onboarding starts on Monday.", "citations": []}

    query_vector = [1.0] + [0.0] * 1535
    result = answers.answer_question(
        viewer_id=7,
        question="When does onboarding start?",
        limit=1,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "invalid_provider_response",
        "answer": None,
        "citations": [],
    }