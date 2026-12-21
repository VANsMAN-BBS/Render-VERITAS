"""Stage 10 FastAPI tests: auth, project CRUD, uploads, extraction and reports."""

from __future__ import annotations

import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.services.runtime import RuntimeConfig
from tests.helpers import build_basic_pair

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}
ROOT = Path(__file__).resolve().parents[1]
STAGE8_DATA = ROOT / "workspace" / "real_epub_test" / "stage8" / "data"


@pytest.fixture()
def api(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TRANSLATION_AUDIT_CORS_ORIGINS", raising=False)
    runtime = RuntimeConfig(
        data_dir=tmp_path / "data",
        api_token=TOKEN,
        stage8_data_dir=STAGE8_DATA,
    )
    app = create_app(runtime_config=runtime)
    with TestClient(app) as client:
        yield client, runtime


def _create(client: TestClient, name: str = "Book") -> dict:
    response = client.post("/api/projects", json={"name": name}, headers=HEADERS)
    assert response.status_code == 201, response.text
    return response.json()


def _upload(
    client: TestClient,
    project_id: str,
    side: str,
    path: Path,
    *,
    filename: str | None = None,
    encoding: str | None = None,
):
    data = {"encoding": encoding} if encoding else {}
    with path.open("rb") as handle:
        return client.post(
            f"/api/projects/{project_id}/imports/{side}",
            files={"file": (filename or path.name, handle, "application/octet-stream")},
            data=data,
            headers=HEADERS,
        )


def _assert_no_absolute_paths(payload: object, tmp_path: Path) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    assert str(tmp_path) not in text
    assert not re.search(r"[A-Za-z]:[\\/]", text)
    assert "/home/" not in text
    assert "/Users/" not in text
    assert TOKEN not in text


def test_health_is_public_and_reports_runtime_state(api) -> None:
    client, runtime = api
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == "0.2.0"
    assert payload["product_version"] == "0.1.0-beta.4"
    assert payload["app_db_ready"] is True
    assert payload["data_dir_writable"] is True
    assert payload["report_dataset_configured"] is True
    assert payload["project_count"] == 0
    _assert_no_absolute_paths(payload, runtime.data_dir.parent)
    assert client.get("/api/health").headers.get("access-control-allow-origin") is None


def test_all_project_routes_require_loopback_token(api) -> None:
    client, _ = api
    missing = client.get("/api/projects")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED"
    wrong = client.get("/api/projects", headers={"X-Translation-Audit-Token": "wrong"})
    assert wrong.status_code == 401
    allowed = client.get("/api/projects", headers=HEADERS)
    assert allowed.status_code == 200
    assert allowed.json() == []
    assert TOKEN not in missing.text
    assert TOKEN not in wrong.text


def test_project_crud_through_api(api) -> None:
    client, runtime = api
    invalid = client.post("/api/projects", json={"name": ""}, headers=HEADERS)
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"

    created = _create(client, "  API Book  ")
    project_id = created["project_id"]
    assert created["name"] == "API Book"
    assert created["status"] == "CREATED"
    assert client.get(f"/api/projects/{project_id}", headers=HEADERS).json()["project_id"] == project_id

    patched = client.patch(
        f"/api/projects/{project_id}", json={"name": "Renamed"}, headers=HEADERS
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Renamed"
    empty_patch = client.patch(f"/api/projects/{project_id}", json={}, headers=HEADERS)
    assert empty_patch.status_code == 400
    assert empty_patch.json()["error"]["code"] == "INVALID_PROJECT"
    null_name = client.patch(
        f"/api/projects/{project_id}", json={"name": None}, headers=HEADERS
    )
    assert null_name.status_code == 400
    assert null_name.json()["error"]["code"] == "INVALID_PROJECT"

    deleted = client.delete(f"/api/projects/{project_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "project_id": project_id}
    assert not runtime.project_dir(project_id).exists()
    assert client.get(f"/api/projects/{project_id}", headers=HEADERS).status_code == 404


def test_txt_upload_extraction_and_repository_queries(api, tmp_path: Path) -> None:
    client, runtime = api
    project = _create(client, "TXT")
    project_id = project["project_id"]
    text_path = tmp_path / "book.txt"
    text_path.write_text(
        "Chapter 1\n\nHello world.\n\nSecond paragraph.\n\nChapter 2\n\nMore text.\n",
        encoding="utf-8",
    )

    uploaded = _upload(client, project_id, "source", text_path)
    assert uploaded.status_code == 201, uploaded.text
    record = uploaded.json()
    assert record["format"] == "TXT"
    assert record["encoding"] == "utf-8"
    assert record["stored_filename"] == "source.txt"
    assert len(record["sha256"]) == 64
    _assert_no_absolute_paths(record, tmp_path)

    files = client.get(f"/api/projects/{project_id}/files", headers=HEADERS).json()
    assert [item["side"] for item in files] == ["source"]
    assert client.get(f"/api/projects/{project_id}", headers=HEADERS).json()["status"] == (
        "PARTIALLY_IMPORTED"
    )

    extraction = client.post(
        f"/api/projects/{project_id}/extraction", json={}, headers=HEADERS
    )
    assert extraction.status_code == 200, extraction.text
    sides = extraction.json()["sides"]
    assert sides["source"]["chapter_count"] == 2
    assert "target" not in sides

    fetched = client.get(
        f"/api/projects/{project_id}/extraction", headers=HEADERS
    ).json()
    assert fetched["sides"]["source"]["status"] == "EXTRACTED"
    assert len(fetched["sides"]["source"]["chapters"]) == 2
    assert fetched["sides"]["target"] is None
    _assert_no_absolute_paths(fetched, tmp_path)

    paragraphs = client.get(
        f"/api/projects/{project_id}/paragraphs",
        params={"side": "source"},
        headers=HEADERS,
    )
    assert paragraphs.status_code == 200
    items = paragraphs.json()["paragraphs"]
    assert items
    assert all(item["char_start"] is not None for item in items)
    _assert_no_absolute_paths(paragraphs.json(), tmp_path)

    dataset = client.get(
        f"/api/projects/{project_id}/report-dataset", headers=HEADERS
    )
    assert dataset.status_code == 200
    assert len(dataset.json()["issues"]) == 78
    assert dataset.json()["metadata"]["project_id"] == project_id
    _assert_no_absolute_paths(dataset.json(), tmp_path)

    assert client.get(f"/api/projects/{project_id}", headers=HEADERS).json()["status"] == (
        "PARTIALLY_IMPORTED"
    )


def test_epub_upload_and_extraction(api, tmp_path: Path) -> None:
    client, _ = api
    source, target = build_basic_pair(tmp_path)
    project = _create(client, "EPUB")
    project_id = project["project_id"]

    source_upload = _upload(client, project_id, "source", source)
    target_upload = _upload(client, project_id, "target", target)
    assert source_upload.status_code == 201
    assert target_upload.status_code == 201
    assert source_upload.json()["format"] == "EPUB"
    assert source_upload.json()["encoding"] is None

    extraction = client.post(
        f"/api/projects/{project_id}/extraction", json={}, headers=HEADERS
    )
    assert extraction.status_code == 200, extraction.text
    assert set(extraction.json()["sides"]) == {"source", "target"}
    assert extraction.json()["sides"]["source"]["chapter_count"] >= 2
    assert extraction.json()["sides"]["target"]["paragraph_count"] > 0

    fetched = client.get(
        f"/api/projects/{project_id}/extraction", headers=HEADERS
    ).json()
    assert fetched["sides"]["source"]["status"] == "EXTRACTED"
    _assert_no_absolute_paths(fetched, tmp_path)


def test_upload_rejections_and_unknown_project(api, tmp_path: Path) -> None:
    client, runtime = api
    project = _create(client, "Uploads")
    project_id = project["project_id"]

    pdf = tmp_path / "notes.pdf"
    pdf.write_text("nope", encoding="utf-8")
    unsupported = _upload(client, project_id, "source", pdf)
    assert unsupported.status_code == 415
    assert unsupported.json()["error"]["code"] == "UNSUPPORTED_FORMAT"

    damaged = tmp_path / "damaged.epub"
    damaged.write_bytes(b"not a zip")
    invalid = _upload(client, project_id, "source", damaged)
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "INVALID_FILE"
    _assert_no_absolute_paths(invalid.json(), tmp_path)

    traversal = tmp_path / "traversal.epub"
    with ZipFile(traversal, "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr("../escape.txt", "escape")
    unsafe = _upload(client, project_id, "source", traversal)
    assert unsafe.status_code == 400
    assert unsafe.json()["error"]["code"] == "INVALID_FILE"

    missing = _upload(client, "PRJ_000000000000", "source", pdf)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "PROJECT_NOT_FOUND"
    assert not (runtime.projects_dir / "PRJ_000000000000").exists()

    assert client.get(f"/api/projects/{project_id}/files", headers=HEADERS).json() == []


def test_upload_filename_is_sanitized(api, tmp_path: Path) -> None:
    client, _ = api
    project = _create(client, "Names")
    project_id = project["project_id"]
    path = tmp_path / "safe.txt"
    path.write_text("Chapter 1\n\nText.\n", encoding="utf-8")
    response = _upload(client, project_id, "source", path, filename="../../evil.txt")
    assert response.status_code == 201, response.text
    assert response.json()["original_filename"] == "evil.txt"
    assert response.json()["stored_filename"] == "source.txt"
    assert ".." not in response.json()["stored_filename"]


def test_upload_size_limit_returns_clear_error(tmp_path: Path) -> None:
    runtime = RuntimeConfig(
        data_dir=tmp_path / "data", api_token=TOKEN, max_upload_mb=1
    )
    app = create_app(runtime_config=runtime)
    large = tmp_path / "large.txt"
    large.write_bytes(b"x" * (1024 * 1024 + 1))
    with TestClient(app) as client:
        project = _create(client, "Large")
        response = _upload(client, project["project_id"], "source", large)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "FILE_TOO_LARGE"
        assert client.get(
            f"/api/projects/{project['project_id']}/files", headers=HEADERS
        ).json() == []


def test_txt_upload_with_explicit_encoding(api, tmp_path: Path) -> None:
    client, _ = api
    project = _create(client, "Encoding")
    project_id = project["project_id"]
    path = tmp_path / "cp1252.txt"
    path.write_bytes("Café.\r\n\r\nNext paragraph.".encode("cp1252"))
    response = _upload(client, project_id, "source", path, encoding="cp1252")
    assert response.status_code == 201, response.text
    assert response.json()["encoding"] == "cp1252"
    extraction = client.post(
        f"/api/projects/{project_id}/extraction", json={}, headers=HEADERS
    )
    assert extraction.status_code == 200
    assert extraction.json()["sides"]["source"]["encoding"] == "cp1252"


def test_two_projects_are_isolated_through_api(api, tmp_path: Path) -> None:
    client, _ = api
    first = _create(client, "First")
    second = _create(client, "Second")
    first_txt = tmp_path / "first.txt"
    second_txt = tmp_path / "second.txt"
    first_txt.write_text("Chapter 1\n\nFirst text.\n", encoding="utf-8")
    second_txt.write_text("Chapter 1\n\nSecond text.\n", encoding="utf-8")
    assert _upload(client, first["project_id"], "source", first_txt).status_code == 201
    assert _upload(client, second["project_id"], "source", second_txt).status_code == 201
    assert client.post(
        f"/api/projects/{first['project_id']}/extraction", json={}, headers=HEADERS
    ).status_code == 200
    second_extraction = client.get(
        f"/api/projects/{second['project_id']}/extraction", headers=HEADERS
    ).json()
    assert second_extraction["sides"]["source"] is None
    assert client.get(
        f"/api/projects/{second['project_id']}/files", headers=HEADERS
    ).json()[0]["side"] == "source"
    first_paragraphs = client.get(
        f"/api/projects/{first['project_id']}/paragraphs",
        params={"side": "source"},
        headers=HEADERS,
    ).json()["paragraphs"]
    second_paragraphs = client.get(
        f"/api/projects/{second['project_id']}/paragraphs",
        params={"side": "source"},
        headers=HEADERS,
    ).json()["paragraphs"]
    assert second_paragraphs == []
    assert first_paragraphs


def test_invalid_extraction_side_is_rejected(api) -> None:
    client, _ = api
    project = _create(client, "Side")
    project_id = project["project_id"]
    response = client.get(
        f"/api/projects/{project_id}/extraction",
        params={"side": "middle"},
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_FILE"
    response = client.post(
        f"/api/projects/{project_id}/extraction",
        json={"side": "middle"},
        headers=HEADERS,
    )
    assert response.status_code == 400


def test_report_dataset_requires_configuration(tmp_path: Path) -> None:
    runtime = RuntimeConfig(data_dir=tmp_path / "data", api_token=TOKEN)
    app = create_app(runtime_config=runtime)
    with TestClient(app) as client:
        project = _create(client, "No dataset")
        response = client.get(
            f"/api/projects/{project['project_id']}/report-dataset", headers=HEADERS
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "REPORT_DATASET_ERROR"
        health = client.get("/api/health").json()
        assert health["report_dataset_configured"] is False


def test_restart_preserves_project_and_extraction(tmp_path: Path) -> None:
    runtime = RuntimeConfig(
        data_dir=tmp_path / "data",
        api_token=TOKEN,
        stage8_data_dir=STAGE8_DATA,
    )
    text_path = tmp_path / "restart.txt"
    text_path.write_text("Chapter 1\n\nPersistent text.\n", encoding="utf-8")
    with TestClient(create_app(runtime_config=runtime)) as client:
        project = _create(client, "Restart")
        project_id = project["project_id"]
        assert _upload(client, project_id, "source", text_path).status_code == 201
        assert client.post(
            f"/api/projects/{project_id}/extraction", json={}, headers=HEADERS
        ).status_code == 200

    with TestClient(create_app(runtime_config=runtime)) as client:
        fetched = client.get(f"/api/projects/{project_id}", headers=HEADERS)
        assert fetched.status_code == 200
        assert fetched.json()["status"] == "PARTIALLY_IMPORTED"
        extraction = client.get(
            f"/api/projects/{project_id}/extraction", headers=HEADERS
        ).json()
        assert extraction["sides"]["source"]["status"] == "EXTRACTED"
        paragraphs = client.get(
            f"/api/projects/{project_id}/paragraphs",
            params={"side": "source"},
            headers=HEADERS,
        ).json()["paragraphs"]
        assert paragraphs[0]["text_preview"] == "Chapter 1"
