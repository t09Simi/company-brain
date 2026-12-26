"""Additional CB-06 upload and metadata checks."""
import json
import os

import httpx
import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo
from app import answers, knowledge
from app.answer_provider import AnswerProviderError
from psycopg.types.json import Jsonb

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)

DOCUMENTS_URL = "/api/v1/documents"
ASK_URL = "/api/v1/knowledge/ask"
OPTIONS_URL = "/api/v1/document-upload-options"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@pytest.fixture
def demo_database(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()
    finance_id = db.execute(
        "SELECT id FROM access_groups WHERE name = 'Finance'"
    ).fetchone()[0]
    return db, finance_id


def make_pdf(page_count=1):
    with pymupdf.open() as pdf:
        for page_number in range(1, page_count + 1):
            pdf.new_page().insert_text((72, 72), f"Fictional document, page {page_number}")
        return pdf.tobytes()


@pytest.fixture
def valid_pdf():
    return make_pdf()


def sign_in(client, email):
    result = client.post("/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert result.status_code == 204, result.text
    return result.headers["X-CSRF-Token"]


@pytest.fixture
def curator(demo_database):
    with TestClient(app) as client:
        yield client, sign_in(client, SECOND_DEMO_EMAIL)


@pytest.fixture
def employee(demo_database):
    with TestClient(app) as client:
        yield client, sign_in(client, DEMO_EMAIL)


def upload_pdf(client, pdf_bytes, title, csrf_token=None, **fields):
    headers = {"X-CSRF-Token": csrf_token} if csrf_token is not None else {}
    return client.post(
        DOCUMENTS_URL,
        headers=headers,
        data={"title": title, "classification": "company", **fields},
        files={"upload": ("demo.pdf", pdf_bytes, "application/pdf")},
    )


def assert_rejected(db, response, *, status, detail, title):
    assert response.status_code == status, response.text
    assert response.json()["detail"] == detail
    assert db.execute(
        "SELECT count(*) FROM documents WHERE title = %s", (title,)
    ).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("group_selection", "detail"),
    [
        ("missing", "Choose at least one access group."),
        ("valid_plus_unknown", "One or more access groups are invalid."),
    ],
)
def test_restricted_upload_rejects_invalid_audience(
    demo_database, curator, valid_pdf, group_selection, detail
):
    db, finance_id = demo_database
    maya, token = curator
    title = f"Restricted audience: {group_selection}"
    fields = {"classification": "restricted"}

    if group_selection == "valid_plus_unknown":
        unknown_id = db.execute("SELECT max(id) + 1 FROM access_groups").fetchone()[0]
        fields["group_ids"] = [str(finance_id), str(unknown_id)]

    response = upload_pdf(maya, valid_pdf, title, token, **fields)

    assert_rejected(db, response, status=422, detail=detail, title=title)


def test_company_upload_rejects_group_grants(demo_database, curator, valid_pdf):
    db, finance_id = demo_database
    maya, token = curator
    title = "Company upload with a group"

    response = upload_pdf(maya, valid_pdf, title, token, group_ids=str(finance_id))

    assert_rejected(
        db, response, status=422,
        detail="Access groups apply only to restricted documents.", title=title,
    )


def test_upload_requires_signed_in_user(demo_database, valid_pdf):
    db, _ = demo_database
    title = "Anonymous upload"

    with TestClient(app) as anonymous:
        response = upload_pdf(anonymous, valid_pdf, title)

    assert_rejected(db, response, status=401, detail="Sign-in required", title=title)


def test_upload_requires_curator_role(demo_database, employee, valid_pdf):
    db, _ = demo_database
    ravi, ravi_token = employee
    title = "Employee upload"

    response = upload_pdf(ravi, valid_pdf, title, ravi_token)

    assert_rejected(
        db, response, status=403,
        detail="Only curators can upload documents.", title=title,
    )


@pytest.mark.parametrize("csrf_source", ["missing", "different_session"])
def test_upload_requires_csrf_token_for_current_session(
    demo_database, curator, employee, valid_pdf, csrf_source
):
    db, _ = demo_database
    maya, _ = curator
    _, ravi_token = employee
    title = f"CSRF token: {csrf_source}"
    invalid_token = ravi_token if csrf_source == "different_session" else None

    response = upload_pdf(maya, valid_pdf, title, invalid_token)

    assert_rejected(db, response, status=403, detail="Invalid CSRF token", title=title)


@pytest.mark.parametrize(
    ("file_case", "status", "detail"),
    [
        ("non_pdf", 415, "Upload a PDF file."),
        ("truncated", 422, "PDF could not be read."),
        ("oversized", 413, "PDF must be 10 MiB or smaller."),
        ("too_many_pages", 422, "PDF must contain between 1 and 50 pages."),
        ("password_required", 422, "Upload a PDF that can be opened without a password."),
    ],
)
def test_upload_rejects_invalid_pdf(demo_database, curator, valid_pdf, file_case, status, detail):
    db, _ = demo_database
    maya, token = curator
    title = f"Invalid file: {file_case}"

    if file_case == "non_pdf":
        payload = b"Fictional text named demo.pdf"
    elif file_case == "truncated":
        payload = b"%PDF-1.7\ntruncated"
    elif file_case == "oversized":
        payload = valid_pdf + b" " * (MAX_UPLOAD_BYTES + 1 - len(valid_pdf))
    elif file_case == "password_required":
        with pymupdf.open(stream=valid_pdf, filetype="pdf") as pdf:
            payload = pdf.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                owner_pw="fixture-owner",
                user_pw="fixture-reader",
            )
    else:
        payload = make_pdf(51)

    response = upload_pdf(maya, payload, title, token)

    assert_rejected(db, response, status=status, detail=detail, title=title)


def test_company_upload_accepts_50_pages_and_needs_no_grants(
    demo_database, curator, employee
):
    db, _ = demo_database
    maya, token = curator
    ravi, _ = employee
    project_id = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()[0]

    response = upload_pdf(maya, make_pdf(50), "Company handbook", token, project_id=project_id)

    assert response.status_code == 201, response.text
    document = response.json()
    assert document["status"] == "pending"
    assert db.execute(
        "SELECT count(*) FROM document_group_grants WHERE document_id = %s",
        (document["id"],),
    ).fetchone()[0] == 0

    db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", (document["id"],))
    visible = ravi.get(f"{DOCUMENTS_URL}/{document['id']}")
    assert visible.status_code == 200, visible.text
    assert visible.json()["title"] == "Company handbook"


def test_upload_rejects_inaccessible_linked_project(demo_database, employee, valid_pdf):
    db, _ = demo_database
    ravi, token = employee
    # Give Ravi upload permission while keeping the project's membership unchanged.
    db.execute("UPDATE users SET role = 'curator' WHERE email = %s", (DEMO_EMAIL,))
    project_id = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-risk-planning'"
    ).fetchone()[0]
    title = "Upload to inaccessible project"

    response = upload_pdf(ravi, valid_pdf, title, token, project_id=project_id)

    assert_rejected(db, response, status=404, detail="Project not found.", title=title)


def test_ready_company_document_still_requires_linked_project_access(
    demo_database, curator, employee, valid_pdf
):
    db, _ = demo_database
    maya, token = curator
    ravi, _ = employee
    project_id = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-risk-planning'"
    ).fetchone()[0]

    upload = upload_pdf(maya, valid_pdf, "Risk notes", token, project_id=project_id)
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["id"]
    db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", (document_id,))

    assert maya.get(f"{DOCUMENTS_URL}/{document_id}").status_code == 200
    denied = ravi.get(f"{DOCUMENTS_URL}/{document_id}")
    missing = ravi.get(f"{DOCUMENTS_URL}/{document_id + 1}")
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json() == {"detail": "Document not found."}
    assert denied.headers["Cache-Control"] == missing.headers["Cache-Control"] == "no-store"


def test_document_and_grants_roll_back_after_a_later_grant_fails(
    demo_database, curator, valid_pdf
):
    db, finance_id = demo_database
    maya, token = curator
    engineering_id = db.execute(
        "SELECT id FROM access_groups WHERE name = 'Engineering'"
    ).fetchone()[0]
    # Fail only the second grant, after the document and Finance grant inserts.
    db.execute("""
        CREATE FUNCTION reject_engineering_grant() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM access_groups
                WHERE id = NEW.group_id AND name = 'Engineering'
            ) THEN
                RAISE foreign_key_violation USING MESSAGE = 'Test grant failure';
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    db.execute("""
        CREATE TRIGGER reject_engineering_grant_before_insert
        BEFORE INSERT ON document_group_grants
        FOR EACH ROW EXECUTE FUNCTION reject_engineering_grant()
    """)
    title = "Document whose second grant fails"

    response = upload_pdf(
        maya, valid_pdf, title, token, classification="restricted",
        group_ids=[str(finance_id), str(engineering_id)],
    )

    assert_rejected(
        db, response, status=409,
        detail="An upload reference changed. Refresh your selections and try again.",
        title=title,
    )
    assert db.execute("SELECT count(*) FROM document_group_grants").fetchone()[0] == 0


def test_upload_options_are_curator_only(demo_database, curator, employee):
    db, finance_id = demo_database
    engineering_id = db.execute(
        "SELECT id FROM access_groups WHERE name = 'Engineering'"
    ).fetchone()[0]
    maya, _ = curator
    ravi, _ = employee

    with TestClient(app) as anonymous:
        assert anonymous.get(OPTIONS_URL).status_code == 401

    assert ravi.get(OPTIONS_URL).status_code == 403
    options = maya.get(OPTIONS_URL)
    assert options.status_code == 200, options.text
    assert options.json() == {
        "groups": [
            {"id": engineering_id, "name": "Engineering"},
            {"id": finance_id, "name": "Finance"},
        ]
    }

def test_project_details_lists_only_ready_documents_the_viewer_can_read(
    demo_database, curator, employee, valid_pdf
):
    db, finance_id = demo_database
    maya, token = curator
    ravi, _ = employee
    project_id, = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()
    url = f"/api/v1/projects/{project_id}"

    company = upload_pdf(
        maya, valid_pdf, "Company guide", token, project_id=project_id
    )
    finance = upload_pdf(
        maya,
        valid_pdf,
        "Finance guide",
        token,
        project_id=project_id,
        classification="restricted",
        group_ids=finance_id,
    )
    assert company.status_code == 201, company.text
    assert finance.status_code == 201, finance.text
    company_id = company.json()["id"]
    finance_document_id = finance.json()["id"]

    pending = maya.get(url)
    assert pending.status_code == 200, pending.text
    assert pending.json()["documents"] == []

    db.execute(
        "UPDATE documents SET status = 'ready' WHERE id IN (%s, %s)",
        (company_id, finance_document_id),
    )

    ravi_result = ravi.get(url)
    maya_result = maya.get(url)
    assert ravi_result.status_code == 200, ravi_result.text
    assert maya_result.status_code == 200, maya_result.text

    company_entry = {"id": company_id, "title": "Company guide"}
    assert ravi_result.json()["documents"] == [company_entry]
    assert maya_result.json()["documents"] == [
        company_entry,
        {"id": finance_document_id, "title": "Finance guide"},
    ]

def test_saved_source_preview_returns_404_after_group_membership_is_revoked(
    demo_database, curator, employee, valid_pdf
):
    db, finance_id = demo_database
    maya, token = curator
    ravi, _ = employee
    project_id, = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()

    uploaded = upload_pdf(
        maya, valid_pdf, "Finance guide", token,
        project_id=project_id, classification="restricted", group_ids=finance_id,
    )
    assert uploaded.status_code == 201, uploaded.text
    document_id = uploaded.json()["id"]

    excerpt = "Fictional Finance excerpt."
    page_spans = [{"page_number": 1, "start": 0, "end": len(excerpt)}]
    db.execute(
        """
        INSERT INTO document_chunks (document_id, ordinal, text, page_spans)
        VALUES (%s, 1, %s, %s)
        """,
        (document_id, excerpt, Jsonb(page_spans)),
    )
    db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", (document_id,))

    saved_url = f"{DOCUMENTS_URL}/{document_id}/chunks/1"
    before = maya.get(saved_url)
    assert before.status_code == 200, before.text
    assert before.headers["Cache-Control"] == "no-store"
    assert before.json() == {
        "document_id": document_id,
        "document_title": "Finance guide",
        "ordinal": 1,
        "excerpt": excerpt,
        "page_spans": page_spans,
    }

    missing = maya.get(f"{DOCUMENTS_URL}/{document_id}/chunks/2")
    denied = ravi.get(saved_url)
    assert missing.status_code == denied.status_code == 404
    assert missing.json() == denied.json() == {"detail": "Source not found."}

    revoked = db.execute(
        """
        DELETE FROM access_group_memberships
        WHERE group_id = %s AND user_id = (SELECT id FROM users WHERE email = %s)
        """,
        (finance_id, SECOND_DEMO_EMAIL),
    )
    assert revoked.rowcount == 1

    assert maya.get(f"/api/v1/projects/{project_id}").status_code == 200
    after = maya.get(saved_url)
    assert after.status_code == 404
    assert after.json() == missing.json()
    assert after.headers["Cache-Control"] == "no-store"

    metadata_denied = ravi.get(f"{DOCUMENTS_URL}/{document_id}")
    assert metadata_denied.status_code == 404

    actor_ids = dict(db.execute("SELECT email, id FROM users").fetchall())
    expected_events = [
        (missing, SECOND_DEMO_EMAIL, "document.preview.read", f"{document_id}:2"),
        (denied, DEMO_EMAIL, "document.preview.read", f"{document_id}:1"),
        (after, SECOND_DEMO_EMAIL, "document.preview.read", f"{document_id}:1"),
        (metadata_denied, DEMO_EMAIL, "document.metadata.read", str(document_id)),
    ]

    for response, email, action, resource_id in expected_events:
        request_id = response.headers["X-Request-ID"]
        (event, created_at), = db.execute(
            """
            SELECT to_jsonb(a) - 'id' - 'created_at', a.created_at
            FROM audit_events AS a
            WHERE a.request_id = %s::uuid
            """,
            (request_id,),
        ).fetchall()
        assert created_at is not None
        assert event == {
            "actor_user_id": actor_ids[email],
            "action": action,
            "resource_id": resource_id,
            "outcome": "unavailable",
            "request_id": request_id,
        }

    assert db.execute("SELECT count(*) FROM audit_events").fetchone() == (4,)

def test_answer_provider_receives_only_authorized_excerpts(demo_database):
    from app.answers import answer_question

    db, finance_group_id = demo_database
    user_ids = dict(db.execute("SELECT email, id FROM users").fetchall())
    ravi_id = user_ids[DEMO_EMAIL]
    maya_id = user_ids[SECOND_DEMO_EMAIL]

    company_excerpt = "Company onboarding starts on Monday."
    finance_marker = "CB10-FINANCE-7F42"
    finance_excerpt = f"Finance onboarding starts on Friday. {finance_marker}"

    query_vector = [1.0, 0.0] + [0.0] * 1534
    company_vector = [1.0, 0.01] + [0.0] * 1534

    documents = [
        ("Company guide", "company", company_excerpt, company_vector),
        ("Finance guide", "restricted", finance_excerpt, query_vector),
    ]

    for title, classification, excerpt, vector in documents:
        (document_id,) = db.execute(
            """
            INSERT INTO documents (title, classification, status, uploaded_by)
            VALUES (%s, %s, 'ready', %s)
            RETURNING id
            """,
            (title, classification, maya_id),
        ).fetchone()

        if classification == "restricted":
            db.execute(
                """
                INSERT INTO document_group_grants (document_id, group_id)
                VALUES (%s, %s)
                """,
                (document_id, finance_group_id),
            )

        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, 1, %s, %s, %s::vector)
            """,
            (
                document_id,
                excerpt,
                Jsonb([{"page_number": 1, "start": 0, "end": len(excerpt)}]),
                json.dumps(vector),
            ),
        )

    def fixed_embeddings(texts):
        return [query_vector.copy() for _ in texts]

    provider_requests = []

    def capture_generation(**request):
        provider_requests.append(json.dumps(request))
        return {
            "answer": "The guide gives an onboarding date.",
            "citations": [
                source["source_id"] for source in request["sources"][:1]
            ],
        }

    for viewer_id in (ravi_id, maya_id):
        answer_question(
            viewer_id=viewer_id,
            question="When does onboarding start?",
            limit=1,
            embed=fixed_embeddings,
            generate=capture_generation,
        )

    assert len(provider_requests) == 2
    ravi_payload, maya_payload = provider_requests

    ravi_sources = json.loads(ravi_payload)["sources"]
    assert [source["text"] for source in ravi_sources] == [company_excerpt]
    assert finance_marker not in ravi_payload

    maya_sources = json.loads(maya_payload)["sources"]
    assert [source["text"] for source in maya_sources] == [finance_excerpt]

def test_answer_is_withheld_when_access_is_revoked_during_generation(
    demo_database, curator, valid_pdf
):
    from app.answers import answer_question

    db, finance_group_id = demo_database
    maya, token = curator
    (maya_id,) = db.execute(
        "SELECT id FROM users WHERE email = %s",
        (SECOND_DEMO_EMAIL,),
    ).fetchone()

    company_excerpt = "Company onboarding starts on Monday."
    finance_excerpt = "The Finance onboarding session is on Friday."
    query_vector = [1.0] + [0.0] * 1535

    documents = [
        ("Company guide", company_excerpt, {}),
        (
            "Finance guide",
            finance_excerpt,
            {"classification": "restricted", "group_ids": finance_group_id},
        ),
    ]

    for title, excerpt, fields in documents:
        uploaded = upload_pdf(maya, valid_pdf, title, token, **fields)
        assert uploaded.status_code == 201, uploaded.text
        document_id = uploaded.json()["id"]

        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, 1, %s, %s, %s::vector)
            """,
            (
                document_id,
                excerpt,
                Jsonb([{"page_number": 1, "start": 0, "end": len(excerpt)}]),
                json.dumps(query_vector),
            ),
        )
        db.execute(
            "UPDATE documents SET status = 'ready' WHERE id = %s",
            (document_id,),
        )

    def generate(*, question, sources):
        source_ids_by_text = {
            source["text"]: source["source_id"] for source in sources
        }
        assert set(source_ids_by_text) == {company_excerpt, finance_excerpt}

        revoked = db.execute(
            """
            DELETE FROM access_group_memberships
            WHERE user_id = %s AND group_id = %s
            RETURNING user_id, group_id
            """,
            (maya_id, finance_group_id),
        ).fetchall()
        assert revoked == [(maya_id, finance_group_id)]

        return {
            "answer": "Onboarding starts Monday. The Finance session is Friday.",
            "citations": [source_ids_by_text[company_excerpt]],
        }

    result = answer_question(
        viewer_id=maya_id,
        question="When does onboarding start?",
        limit=2,
        embed=lambda texts: [query_vector],
        generate=generate,
    )

    assert result == {
        "status": "access_revoked",
        "answer": None,
        "citations": [],
    }

@pytest.fixture
def answer_calls(monkeypatch):
    calls = []
    monkeypatch.setenv("OPENAI_API_KEY", "cb10-test-key")

    def fake_answer_question(**kwargs):
        calls.append(kwargs)
        return {
            "status": "insufficient_evidence",
            "answer": None,
            "citations": [],
        }

    monkeypatch.setattr(answers, "answer_question", fake_answer_question)
    return calls


def test_ask_requires_a_signed_in_viewer(answer_calls, demo_database):
    with TestClient(app) as anonymous:
        response = anonymous.post(ASK_URL, json={"question": "When is onboarding?"})

    assert response.status_code == 401, response.text
    assert answer_calls == []


def test_ask_uses_the_session_viewer_id(answer_calls, demo_database, employee):
    db, _ = demo_database
    ravi, csrf_token = employee
    user_ids = dict(db.execute("SELECT email, id FROM users").fetchall())
    question = "When is onboarding?"

    response = ravi.post(
        ASK_URL,
        headers={"X-CSRF-Token": csrf_token},
        json={"question": question, "viewer_id": user_ids[SECOND_DEMO_EMAIL]},
    )

    assert response.status_code == 200, response.text
    (call,) = answer_calls
    assert call["viewer_id"] == user_ids[DEMO_EMAIL]
    assert call["question"] == question


@pytest.mark.parametrize("csrf_source", ["missing", "different_session"])
def test_ask_rejects_invalid_csrf_before_answering(
    answer_calls, employee, curator, csrf_source
):
    ravi, _ = employee
    _, maya_token = curator
    headers = (
        {"X-CSRF-Token": maya_token}
        if csrf_source == "different_session"
        else {}
    )

    response = ravi.post(
        ASK_URL,
        headers=headers,
        json={"question": "When is onboarding?"},
    )

    assert response.status_code == 403, response.text
    assert answer_calls == []

def test_ask_project_scope_reaches_retrieval(monkeypatch, demo_database, employee):
    db, _ = demo_database
    ravi, csrf_token = employee
    (ravi_id,) = db.execute(
        "SELECT id FROM users WHERE email = %s",
        (DEMO_EMAIL,),
    ).fetchone()
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = %s",
        ("cb-demo-onboarding-ai",),
    ).fetchone()

    question = "When is onboarding?"
    query_embedding = [1.0] + [0.0] * 1535
    retrieval_calls = []

    def embed(texts):
        assert texts == [question]
        return [query_embedding]

    def retrieve(**kwargs):
        retrieval_calls.append(kwargs)
        return []

    def unexpected_generate(**kwargs):
        raise AssertionError("Generation ran without retrieved evidence")

    monkeypatch.setenv("OPENAI_API_KEY", "cb10-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", embed)
    monkeypatch.setattr(answers, "retrieve_chunks", retrieve)
    monkeypatch.setattr(knowledge, "generate_answer", unexpected_generate)

    response = ravi.post(
        ASK_URL,
        headers={"X-CSRF-Token": csrf_token},
        json={"question": question, "project_id": project_id},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "insufficient_evidence",
        "answer": None,
        "citations": [],
    }

    (call,) = retrieval_calls
    assert call["viewer_id"] == ravi_id
    assert call["project_id"] == project_id
    assert call["query_embedding"] == query_embedding


def test_ask_project_scope_hides_unavailable_projects(
    monkeypatch, demo_database, employee
):
    db, _ = demo_database
    ravi, csrf_token = employee
    (hidden_project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = %s",
        ("cb-demo-risk-planning",),
    ).fetchone()
    (missing_project_id,) = db.execute(
        "SELECT max(id) + 1 FROM projects"
    ).fetchone()

    def unexpected_embed(texts):
        raise AssertionError("Embedding ran for an unavailable project")

    monkeypatch.setenv("OPENAI_API_KEY", "cb10-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", unexpected_embed)

    responses = [
        ravi.post(
            ASK_URL,
            headers={"X-CSRF-Token": csrf_token},
            json={"question": "When is onboarding?", "project_id": project_id},
        )
        for project_id in (hidden_project_id, missing_project_id)
    ]

    assert [response.status_code for response in responses] == [404, 404]
    assert responses[0].json() == responses[1].json() == {
        "detail": "Project unavailable"
    }

def test_ask_citation_opens_source_preview(
    monkeypatch, demo_database, curator, employee
):
    db, _ = demo_database
    maya, maya_csrf = curator
    ravi, ravi_csrf = employee
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = %s",
        ("cb-demo-onboarding-ai",),
    ).fetchone()

    title = "Onboarding guide"
    uploaded = upload_pdf(
        maya, make_pdf(4), title, maya_csrf, project_id=project_id
    )
    assert uploaded.status_code == 201, uploaded.text
    document_id = uploaded.json()["id"]

    ordinal = 3
    excerpt = "Fictional document, page 4"
    page_spans = [{"page_number": 4, "start": 0, "end": len(excerpt)}]
    query_vector = [1.0] + [0.0] * 1535

    db.execute(
        """
        INSERT INTO document_chunks
            (document_id, ordinal, text, page_spans, embedding)
        VALUES (%s, %s, %s, %s, %s::vector)
        """,
        (document_id, ordinal, excerpt, Jsonb(page_spans), json.dumps(query_vector)),
    )
    db.execute(
        "UPDATE documents SET status = 'ready' WHERE id = %s",
        (document_id,),
    )

    answer_text = "Page 4 says: Fictional document, page 4."

    def generate(*, client, question, sources):
        (source,) = sources
        assert source["text"] == excerpt
        return {"answer": answer_text, "citations": [source["source_id"]]}

    monkeypatch.setenv("OPENAI_API_KEY", "cb10-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", lambda texts: [query_vector])
    monkeypatch.setattr(knowledge, "generate_answer", generate)

    response = ravi.post(
        ASK_URL,
        headers={"X-CSRF-Token": ravi_csrf},
        json={"question": "What does page 4 say?", "project_id": project_id},
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["status"] == "answered"
    assert answer["answer"] == answer_text
    (citation,) = answer["citations"]

    preview_url = (
        f"{DOCUMENTS_URL}/{citation['document_id']}/chunks/{citation['ordinal']}"
    )
    preview = ravi.get(preview_url)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "document_id": document_id,
        "document_title": title,
        "ordinal": ordinal,
        "excerpt": excerpt,
        "page_spans": page_spans,
    }

def test_offline_maya_ravi_knowledge_access(
    monkeypatch, demo_database, curator, employee
):
    from app.answer_provider import generate_answer

    db, finance_group_id = demo_database
    maya, maya_csrf = curator
    ravi, ravi_csrf = employee
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()

    finance_question = "Who approves a budget exception?"
    company_question = "Where is the expense form?"
    finance_excerpt = "Budget exceptions require approval from the Finance lead."
    company_excerpt = "The expense form is on the staff portal."
    finance_title = "Finance guide"
    ordinal = 1

    def vector(x, y):
        return [x, y] + [0.0] * 1534

    def publish_guide(title, pages, embedding, **access_fields):
        with pymupdf.open() as pdf:
            for page_text in pages:
                pdf.new_page().insert_text((72, 72), page_text)
            pdf_bytes = pdf.tobytes()

        uploaded = upload_pdf(
            maya, pdf_bytes, title, maya_csrf, project_id=project_id, **access_fields
        )
        assert uploaded.status_code == 201, uploaded.text
        document_id = uploaded.json()["id"]
        excerpt = pages[-1]
        page_spans = [{"page_number": len(pages), "start": 0, "end": len(excerpt)}]
        db.execute(
            """
            INSERT INTO document_chunks
                (document_id, ordinal, text, page_spans, embedding)
            VALUES (%s, %s, %s, %s, %s::vector)
            """,
            (document_id, ordinal, excerpt, Jsonb(page_spans), json.dumps(embedding)),
        )
        db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", (document_id,))
        return document_id

    finance_id = publish_guide(
        finance_title,
        ["Finance guide cover page.", finance_excerpt],
        vector(1.0, 0.0),
        classification="restricted",
        group_ids=finance_group_id,
    )
    company_id = publish_guide("Company guide", [company_excerpt], vector(1.0, 2.0))

    # The Finance query matches only the Finance chunk. The company query puts
    # both chunks within the distance cutoff, with the Finance chunk first.
    query_vectors = {
        finance_question: vector(1.0, 0.0),
        company_question: vector(1.0, 0.5),
    }
    expected_answers = {
        finance_question: finance_excerpt,
        company_question: company_excerpt,
    }
    provider_requests = []

    def record_request(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/responses"
        payload = json.loads(request.content)
        provider_requests.append(payload)
        user_input = json.loads(payload["input"][1]["content"])
        answer = expected_answers[user_input["question"]]
        source_id = next(
            source["source_id"]
            for source in user_input["sources"]
            if source["text"] == answer
        )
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
            transport=httpx.MockTransport(record_request),
        ) as offline_client:
            return generate_answer(client=offline_client, question=question, sources=sources)

    def embed_offline(texts):
        return [query_vectors[text] for text in texts]

    monkeypatch.setenv("OPENAI_API_KEY", "cb14-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", embed_offline)
    monkeypatch.setattr(knowledge, "generate_answer", generate_offline)

    def ask(client, csrf_token, question):
        response = client.post(
            ASK_URL,
            headers={"X-CSRF-Token": csrf_token},
            json={"question": question, "project_id": project_id},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def last_provider_input():
        return json.loads(provider_requests[-1]["input"][1]["content"])

    maya_answer = ask(maya, maya_csrf, finance_question)
    assert maya_answer == {
        "status": "answered",
        "answer": finance_excerpt,
        "citations": [{"document_id": finance_id, "ordinal": ordinal}],
    }
    assert len(provider_requests) == 1
    assert last_provider_input() == {
        "question": finance_question,
        "sources": [{"source_id": "S1", "text": finance_excerpt}],
    }

    (citation,) = maya_answer["citations"]
    preview_url = f"{DOCUMENTS_URL}/{citation['document_id']}/chunks/{citation['ordinal']}"
    preview = maya.get(preview_url)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "document_id": finance_id,
        "document_title": finance_title,
        "ordinal": ordinal,
        "excerpt": finance_excerpt,
        "page_spans": [{"page_number": 2, "start": 0, "end": len(finance_excerpt)}],
    }

    insufficient = {"status": "insufficient_evidence", "answer": None, "citations": []}
    assert ask(ravi, ravi_csrf, finance_question) == insufficient
    assert len(provider_requests) == 1

    missing = maya.get(f"{DOCUMENTS_URL}/{finance_id}/chunks/{ordinal + 1}")
    denied = ravi.get(preview_url)
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json() == {"detail": "Source not found."}

    expected_company_answer = {
        "status": "answered",
        "answer": company_excerpt,
        "citations": [{"document_id": company_id, "ordinal": ordinal}],
    }
    assert ask(maya, maya_csrf, company_question) == expected_company_answer
    assert len(provider_requests) == 2
    assert last_provider_input() == {
        "question": company_question,
        "sources": [
            {"source_id": "S1", "text": finance_excerpt},
            {"source_id": "S2", "text": company_excerpt},
        ],
    }

    assert ask(ravi, ravi_csrf, company_question) == expected_company_answer
    assert len(provider_requests) == 3
    assert last_provider_input() == {
        "question": company_question,
        "sources": [{"source_id": "S1", "text": company_excerpt}],
    }
    assert finance_excerpt not in json.dumps(provider_requests[-1])

    revoked = db.execute(
        """
        DELETE FROM access_group_memberships
        WHERE group_id = %s AND user_id = (SELECT id FROM users WHERE email = %s)
        """,
        (finance_group_id, SECOND_DEMO_EMAIL),
    )
    assert revoked.rowcount == 1
    revoked_preview = maya.get(preview_url)
    assert revoked_preview.status_code == 404
    assert revoked_preview.json() == missing.json()
    assert ask(maya, maya_csrf, finance_question) == insufficient
    assert len(provider_requests) == 3


def mock_indexing_provider(monkeypatch, reply):
    # Install after creating the API TestClients so their transport stays in place.
    real_client = httpx.Client

    def open_provider_client(**kwargs):
        assert kwargs["base_url"] == "https://api.openai.com/v1/"
        return real_client(transport=httpx.MockTransport(reply), **kwargs)

    monkeypatch.setenv("OPENAI_API_KEY", "cb14-ingestion-test-key")
    monkeypatch.setattr(httpx, "Client", open_provider_client)


def test_uploaded_pdf_is_searchable_after_indexing_rate_limit(
    monkeypatch, demo_database, curator, employee
):
    from datetime import timedelta

    from app.document_worker import process_next_document
    from app.embeddings import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL
    from app.indexing import process_next_indexing_document

    db, _ = demo_database
    maya, maya_csrf = curator
    ravi, ravi_csrf = employee
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()

    title = "Onboarding equipment pickup guide"
    excerpt = "New hires pick up their onboarding equipment in Room Juniper."
    question = "Where do new hires pick up their equipment?"
    answer = "New hires pick up their equipment in Room Juniper."
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((72, 72), excerpt)
        pdf_bytes = pdf.tobytes()

    embedding = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
    embedding_inputs = []
    answer_inputs = []
    retry_after_seconds = 120

    def provider_reply(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        payload = json.loads(request.content)
        if request.url.path == "/v1/embeddings":
            (text,) = payload["input"]
            assert text in (excerpt, question)
            embedding_inputs.append(text)
            if embedding_inputs == [excerpt]:
                return httpx.Response(
                    429,
                    headers={"Retry-After": str(retry_after_seconds)},
                    json={"error": {"type": "rate_limit_error"}},
                )
            return httpx.Response(
                200,
                json={"model": EMBEDDING_MODEL, "data": [{"index": 0, "embedding": embedding}]},
            )

        assert request.url.path == "/v1/responses"
        provider_input = json.loads(payload["input"][1]["content"])
        answer_inputs.append(provider_input)
        (source,) = provider_input["sources"]
        assert source["text"] == excerpt
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps({"answer": answer, "citations": [source["source_id"]]}),
                            }
                        ],
                    }
                ],
            },
        )

    mock_indexing_provider(monkeypatch, provider_reply)

    upload = upload_pdf(maya, pdf_bytes, title, maya_csrf, project_id=project_id)
    assert upload.status_code == 201, upload.text
    assert upload.json()["status"] == "pending"
    document_id = upload.json()["id"]
    document_url = f"{DOCUMENTS_URL}/{document_id}"
    preview_url = f"{document_url}/chunks/1"

    def check_uploader_status(status, failure_message=None):
        response = maya.get(f"{document_url}/status")
        assert response.status_code == 200, response.text
        assert response.json() == {"status": status, "failure_message": failure_message}

    def ask_as_ravi():
        response = ravi.post(
            ASK_URL,
            headers={"X-CSRF-Token": ravi_csrf},
            json={"question": question, "project_id": project_id},
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert process_next_document() is True
    (attempt_started_at,) = db.execute("SELECT CURRENT_TIMESTAMP").fetchone()
    assert process_next_indexing_document() is True
    check_uploader_status("extracted", "Text extracted. Indexing will retry shortly.")
    failures, retry_at = db.execute(
        "SELECT index_failures, index_retry_at FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone()
    assert failures == 1
    assert retry_at is not None
    assert retry_at >= attempt_started_at + timedelta(seconds=retry_after_seconds)
    assert process_next_indexing_document() is False
    assert embedding_inputs == [excerpt]

    assert ravi.get(preview_url).status_code == 404
    assert ask_as_ravi() == {
        "status": "insufficient_evidence",
        "answer": None,
        "citations": [],
    }
    assert answer_inputs == []

    db.execute(
        "UPDATE documents SET index_retry_at = CURRENT_TIMESTAMP WHERE id = %s",
        (document_id,),
    )
    assert process_next_indexing_document() is True
    check_uploader_status("ready")
    assert db.execute(
        "SELECT index_failures, index_retry_at FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone() == (0, None)

    result = ask_as_ravi()
    assert result == {
        "status": "answered",
        "answer": answer,
        "citations": [{"document_id": document_id, "ordinal": 1}],
    }
    assert embedding_inputs == [excerpt, question, excerpt, question]
    assert answer_inputs == [{
        "question": question,
        "sources": [{"source_id": "S1", "text": excerpt}],
    }]
    (citation,) = result["citations"]
    url = f"{DOCUMENTS_URL}/{citation['document_id']}/chunks/{citation['ordinal']}"
    preview = ravi.get(url)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        **citation,
        "document_title": title,
        "excerpt": excerpt,
        "page_spans": [{"page_number": 2, "start": 0, "end": len(excerpt)}],
    }


def test_uploaded_pdf_indexing_quota_exhaustion_is_terminal(
    monkeypatch, demo_database, curator, employee, valid_pdf
):
    from app.document_worker import process_next_document
    from app.embeddings import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL
    from app.indexing import process_next_indexing_document

    db, _ = demo_database
    maya, maya_csrf = curator
    ravi, ravi_csrf = employee
    (project_id,) = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()

    excerpt = "Fictional document, page 1"
    question = "What text appears on page 1 of the onboarding handout?"
    embedding = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
    embedding_inputs = []

    def provider_reply(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/embeddings", "A failed document must never reach generation."
        (text,) = json.loads(request.content)["input"]
        assert text in (excerpt, question)
        embedding_inputs.append(text)
        if embedding_inputs == [excerpt]:
            return httpx.Response(
                429,
                json={
                    "error": {
                        "type": "insufficient_quota",
                        "code": "credit_balance_exhausted",
                    }
                },
            )
        return httpx.Response(
            200,
            json={"model": EMBEDDING_MODEL, "data": [{"index": 0, "embedding": embedding}]},
        )

    mock_indexing_provider(monkeypatch, provider_reply)
    upload = upload_pdf(maya, valid_pdf, "Onboarding handout", maya_csrf, project_id=project_id)
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["id"]
    document_url = f"{DOCUMENTS_URL}/{document_id}"

    assert process_next_document() is True
    assert process_next_indexing_document() is True
    status = maya.get(f"{document_url}/status")
    assert status.status_code == 200, status.text
    assert status.json() == {
        "status": "failed",
        "failure_message": "Text extracted, but indexing failed.",
    }
    assert db.execute(
        "SELECT index_failures, index_retry_at FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone() == (1, None)
    assert process_next_indexing_document() is False
    assert embedding_inputs == [excerpt]

    # Ravi's question gets an embedding even though the PDF failed to index.
    response = ravi.post(
        ASK_URL,
        headers={"X-CSRF-Token": ravi_csrf},
        json={"question": question, "project_id": project_id},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "insufficient_evidence",
        "answer": None,
        "citations": [],
    }
    assert embedding_inputs == [excerpt, question]

    preview = ravi.get(f"{document_url}/chunks/1")
    assert preview.status_code == 404, preview.text
    assert preview.json() == {"detail": "Source not found."}


def test_ask_returns_503_when_generation_fails(monkeypatch, employee):
    ravi, csrf_token = employee
    excerpt = "Onboarding starts on Monday."
    relevant_chunk = {
        "document_id": 42,
        "ordinal": 1,
        "text": excerpt,
        "distance": 0.10,
    }
    query_vector = [1.0] + [0.0] * 1535
    generation_calls = []

    def generate(*, client, question, sources):
        generation_calls.append([source["text"] for source in sources])
        raise AnswerProviderError("simulated upstream timeout")

    monkeypatch.setenv("OPENAI_API_KEY", "cb10-test-key")
    monkeypatch.setattr(knowledge, "embed_texts", lambda texts: [query_vector])
    monkeypatch.setattr(answers, "retrieve_chunks", lambda **kwargs: [relevant_chunk])
    monkeypatch.setattr(knowledge, "generate_answer", generate)

    response = ravi.post(
        ASK_URL,
        headers={"X-CSRF-Token": csrf_token},
        json={"question": "When does onboarding start?"},
    )

    assert generation_calls == [[excerpt]]
    assert response.status_code == 503, response.text
    assert response.json() == {"detail": "Answer service temporarily unavailable."}