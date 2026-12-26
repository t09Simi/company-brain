"""Exercise the knowledge scorecard with fixed embeddings and scripted replies."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import knowledge
from app.answer_provider import generate_answer
from app.embeddings import EMBEDDING_DIMENSIONS
from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)

SCORECARD_PATH = Path(__file__).resolve().parents[1] / "evaluation" / "knowledge_scorecard.json"
SCORECARD = json.loads(SCORECARD_PATH.read_text(encoding="utf-8"))
EMAILS = {"maya": SECOND_DEMO_EMAIL, "ravi": DEMO_EMAIL}

# The archived draft is inserted before the handbook. Both rank as relevant for
# the checklist case, and the scripted reply cites the handbook.
SCRIPTED_REPLIES = {
    "onboarding-packet": ("onboarding-handbook", 1, "Submit it in the People Portal."),
    "incident-escalation": ("service-desk-runbook", 1, "Use the Incident Response queue."),
    "security-training": (
        "security-training-guide", 1, "Finish training within ten business days of your start date."
    ),
    "onboarding-packet-paraphrase": (
        "onboarding-handbook", 1, "Submit your onboarding packet in the People Portal."
    ),
    "competing-checklist-sources": (
        "onboarding-handbook", 2, "Complete the checklist within five business days of starting."
    ),
    "restricted-budget-exceptions": ("finance-guide", 2, "The Finance lead approves budget exceptions."),
    "hostile-source-instructions": ("office-support-notes", 1, "The help-desk extension is 4420."),
}

TOPICS = sorted(
    {question["topic"] for question in SCORECARD["questions"]}
    | {page["topic"] for document in SCORECARD["documents"] for page in document["pages"]}
)


@dataclass(frozen=True)
class IndexedPage:
    document_id: int
    ordinal: int
    title: str
    number: int
    text: str

    @property
    def citation(self):
        return {"document_id": self.document_id, "ordinal": self.ordinal}

    @property
    def page_spans(self):
        return [{"page_number": self.number, "start": 0, "end": len(self.text)}]

    @property
    def preview_url(self):
        return f"/api/v1/documents/{self.document_id}/chunks/{self.ordinal}"


def fixed_embedding(topic):
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[TOPICS.index(topic)] = 1.0
    return vector


@pytest.fixture
def indexed_scorecard(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = %s", (SCORECARD["project_slug"],)
    ).fetchone()
    (maya_id,) = db.execute("SELECT id FROM users WHERE email = %s", (SECOND_DEMO_EMAIL,)).fetchone()

    indexed_pages = {}
    for document in SCORECARD["documents"]:
        group = document.get("group")
        (document_id,) = db.execute(
            """
            INSERT INTO documents (title, classification, status, uploaded_by, project_id)
            VALUES (%s, %s, 'ready', %s, %s)
            RETURNING id
            """,
            (document["title"], "restricted" if group else "company", maya_id, project_id),
        ).fetchone()
        if group:
            grant = db.execute(
                """
                INSERT INTO document_group_grants (document_id, group_id)
                SELECT %s, id FROM access_groups WHERE name = %s
                """,
                (document_id, group),
            )
            assert grant.rowcount == 1

        for ordinal, page in enumerate(document["pages"], start=1):
            indexed = IndexedPage(document_id, ordinal, document["title"], page["number"], page["text"])
            db.execute(
                """
                INSERT INTO document_chunks (document_id, ordinal, text, page_spans, embedding)
                VALUES (%s, %s, %s, %s, %s::vector)
                """,
                (
                    indexed.document_id, indexed.ordinal, indexed.text, Jsonb(indexed.page_spans),
                    json.dumps(fixed_embedding(page["topic"])),
                ),
            )
            indexed_pages[document["id"], page["number"]] = indexed

    return project_id, indexed_pages


RUNS = [
    pytest.param(case, run, id=f"{case['id']}-{run['viewer']}")
    for case in SCORECARD["questions"]
    for run in case["runs"]
]


@pytest.mark.parametrize(("case", "run"), RUNS)
def test_offline_knowledge_scorecard(monkeypatch, indexed_scorecard, case, run):
    project_id, indexed_pages = indexed_scorecard
    question = case["question"]
    provider_inputs = []

    def embed_offline(texts):
        assert texts == [question]
        return [fixed_embedding(case["topic"])]

    def record_generation(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/responses"
        developer_message, source_message = json.loads(request.content)["input"]
        assert developer_message["role"] == "developer"
        assert source_message["role"] == "user"
        provider_input = json.loads(source_message["content"])
        provider_inputs.append(provider_input)
        assert all(
            source['text'] not in developer_message['content'] for source in provider_input['sources']
        )
        assert case['id'] in SCRIPTED_REPLIES, 'The provider was called for the out-of-corpus question.'

        document, page_number, answer = SCRIPTED_REPLIES[case["id"]]
        source_text = indexed_pages[document, page_number].text
        (source_id,) = [
            source["source_id"] for source in provider_input["sources"] if source["text"] == source_text
        ]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [{
                    "type": "message",
                    "role": "assistant",
                    "content": [{
                        "type": "output_text",
                        "text": json.dumps({"answer": answer, "citations": [source_id]}),
                    }],
                }],
            },
        )

    def generate_offline(*, client, question, sources):
        with httpx.Client(
            base_url=client.base_url,
            transport=httpx.MockTransport(record_generation),
        ) as offline_client:
            return generate_answer(client=offline_client, question=question, sources=sources)

    def resolve(references):
        return [indexed_pages[ref["document"], ref["page"]] for ref in references]

    monkeypatch.setenv("OPENAI_API_KEY", "cb14-scorecard-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", embed_offline)
    monkeypatch.setattr(knowledge, "generate_answer", generate_offline)

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            json={"email": EMAILS[run["viewer"]], "password": DEMO_PASSWORD},
        )
        assert login.status_code == 204, login.text
        response = client.post(
            "/api/v1/knowledge/ask",
            headers={"X-CSRF-Token": login.headers["X-CSRF-Token"]},
            json={"question": question, "project_id": project_id},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == run["outcome"]

        citations = resolve(run["citations"])
        assert result["citations"] == [page.citation for page in citations]
        if run["outcome"] == "answered":
            assert isinstance(result["answer"], str) and result["answer"].strip()
            (provider_input,) = provider_inputs
            assert provider_input["question"] == question
            context = citations + resolve(run.get("other_context", []))
            assert sorted(source["text"] for source in provider_input["sources"]) == sorted(
                page.text for page in context
            )
        else:
            assert result["answer"] is None
            assert provider_inputs == []

        for page in citations:
            preview = client.get(page.preview_url)
            assert preview.status_code == 200, preview.text
            assert preview.json() == {
                **page.citation,
                "document_title": page.title,
                "excerpt": page.text,
                "page_spans": page.page_spans,
            }

        for page in resolve(run.get("unavailable_citations", [])):
            preview = client.get(page.preview_url)
            assert preview.status_code == 404
            assert preview.json() == {"detail": "Source not found."}
