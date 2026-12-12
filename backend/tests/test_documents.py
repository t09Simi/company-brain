import os

import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import app
from app.seed_demo import DEMO_EMAIL, DEMO_PASSWORD, SECOND_DEMO_EMAIL, main as seed_demo
from app.document_worker import process_next_document

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_POSTGRES_TESTS") != "1",
    reason="Set RUN_POSTGRES_TESTS=1 to run against local PostgreSQL",
)


def test_restricted_document_requires_ready_status_and_group(migration_schema):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()

    group_id = db.execute(
        "SELECT id FROM access_groups WHERE name = 'Finance'"
    ).fetchone()[0]
    project_id = db.execute(
        "SELECT id FROM projects WHERE slug = 'cb-demo-onboarding-ai'"
    ).fetchone()[0]

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Fictional Finance demo")
        pdf_bytes = pdf.tobytes()

    with TestClient(app) as maya, TestClient(app) as ravi:
        maya_login = maya.post(
            "/auth/login", json={"email": SECOND_DEMO_EMAIL, "password": DEMO_PASSWORD}
        )
        ravi_login = ravi.post(
            "/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
        )
        assert maya_login.status_code == ravi_login.status_code == 204
        assert ravi.get(f"/api/v1/projects/{project_id}").status_code == 200

        upload = maya.post(
            "/api/v1/documents",
            headers={"X-CSRF-Token": maya_login.headers["X-CSRF-Token"]},
            data={
                "title": "Finance demo",
                "classification": "restricted",
                "project_id": str(project_id),
                "group_ids": str(group_id),
            },
            files={"upload": ("finance.pdf", pdf_bytes, "application/pdf")},
        )
        assert upload.status_code == 201, upload.text
        assert upload.json()["status"] == "pending"

        document_id = upload.json()["id"]
        url = f"/api/v1/documents/{document_id}"
        assert maya.get(url).status_code == 404

        db.execute("UPDATE documents SET status = 'ready' WHERE id = %s", (document_id,))

        visible = maya.get(url)
        assert visible.status_code == 200, visible.text
        assert visible.json()["title"] == "Finance demo"
        assert ravi.get(url).status_code == 404

@pytest.mark.parametrize(
    ("image_only", "expected_status", "expected_reason", "expected_chunks"),
    [
        pytest.param(True, "failed", "no_extractable_text", 0, id="image-only"),
        pytest.param(False, "extracted", None, 1, id="selectable-text"),
    ],
)
def test_uploader_sees_worker_result_for_company_pdf(
    migration_schema, image_only, expected_status, expected_reason, expected_chunks
):
    db = migration_schema
    command.upgrade(Config("alembic.ini"), "head")
    seed_demo()

    with pymupdf.open() as pdf:
        page = pdf.new_page(width=240, height=120)
        page.insert_text((20, 50), "Read the onboarding guide.")
        if image_only:
            image = page.get_pixmap()
            with pymupdf.open() as scan:
                scan_page = scan.new_page(width=page.rect.width, height=page.rect.height)
                scan_page.insert_image(scan_page.rect, pixmap=image)
                pdf_bytes = scan.tobytes()
        else:
            pdf_bytes = pdf.tobytes()

    with TestClient(app) as maya, TestClient(app) as ravi:
        maya_login = maya.post(
            "/auth/login", json={"email": SECOND_DEMO_EMAIL, "password": DEMO_PASSWORD}
        )
        ravi_login = ravi.post(
            "/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
        )
        assert maya_login.status_code == ravi_login.status_code == 204

        upload = maya.post(
            "/api/v1/documents",
            headers={"X-CSRF-Token": maya_login.headers["X-CSRF-Token"]},
            data={"title": "Onboarding guide", "classification": "company"},
            files={"upload": ("onboarding.pdf", pdf_bytes, "application/pdf")},
        )
        assert upload.status_code == 201, upload.text
        assert upload.json()["status"] == "pending"
        document_id = upload.json()["id"]

        assert process_next_document() is True
        assert process_next_document() is False

        url = f"/api/v1/documents/{document_id}"
        status = maya.get(f"{url}/status")
        assert status.status_code == 200, status.text
        assert status.json()["status"] == expected_status
        if image_only:
            assert "selectable text" in status.json()["failure_message"]
        else:
            assert status.json()["failure_message"] is None

        assert ravi.get(f"{url}/status").status_code == 404
        assert maya.get(url).status_code == 404

    assert db.execute(
        "SELECT status, failure_reason FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone() == (expected_status, expected_reason)
    assert db.execute(
        "SELECT count(*) FROM document_chunks WHERE document_id = %s",
        (document_id,),
    ).fetchone() == (expected_chunks,)
