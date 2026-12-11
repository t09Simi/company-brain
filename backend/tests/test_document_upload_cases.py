"""Additional CB-06 upload and metadata checks."""

import os

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)

DOCUMENTS_URL = "/api/v1/documents"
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
