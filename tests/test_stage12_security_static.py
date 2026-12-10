"""Stage 12 local session, Origin, CSRF and static hosting tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.services.runtime import RuntimeConfig


def _runtime(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(data_dir=tmp_path / "data", api_token="token-123")


def test_session_bootstrap_and_origin_rejection(tmp_path: Path) -> None:
    app = create_app(runtime_config=_runtime(tmp_path), credential_store=MemoryCredentialStore())
    with TestClient(app) as client:
        session = client.get("/api/session")
        assert session.status_code == 200
        payload = session.json()
        assert payload["token"] == "token-123"
        assert payload["csrf_token"]
        assert "api_key" not in json.dumps(payload)

        rejected = client.get("/api/session", headers={"Origin": "https://evil.example"})
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "LOCAL_SECURITY_REJECTED"


def test_write_requires_csrf_when_browser_origin_is_present(tmp_path: Path) -> None:
    app = create_app(runtime_config=_runtime(tmp_path), credential_store=MemoryCredentialStore())
    with TestClient(app) as client:
        session = client.get("/api/session").json()
        headers = {
            "X-Translation-Audit-Token": session["token"],
            "Origin": "http://127.0.0.1:5173",
        }
        missing = client.post("/api/projects", json={"name": "Book"}, headers=headers)
        assert missing.status_code == 403
        assert missing.json()["error"]["code"] == "LOCAL_SECURITY_REJECTED"

        headers["X-Translation-Audit-CSRF"] = session["csrf_token"]
        accepted = client.post("/api/projects", json={"name": "Book"}, headers=headers)
        assert accepted.status_code == 201, accepted.text

        evil = client.get("/api/projects", headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403


def test_fastapi_serves_built_spa_without_shadowing_api(tmp_path: Path) -> None:
    dist = tmp_path / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>SPA ROOT</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    monkey = __import__("os")
    old = monkey.environ.get("TRANSLATION_AUDIT_WEB_DIST")
    monkey.environ["TRANSLATION_AUDIT_WEB_DIST"] = str(dist)
    try:
        app = create_app(runtime_config=_runtime(tmp_path), credential_store=MemoryCredentialStore())
        with TestClient(app) as client:
            assert client.get("/").text == "<html><body>SPA ROOT</body></html>"
            assert client.get("/projects/PRJ_1").text == "<html><body>SPA ROOT</body></html>"
            assert client.get("/assets/app.js").text == "console.log('ok')"
            assert client.get("/api/health").json()["status"] == "ok"
            missing_api = client.get("/api/does-not-exist")
            assert missing_api.status_code == 404
            assert missing_api.json()["error"]["code"] == "HTTP_404"
    finally:
        if old is None:
            monkey.environ.pop("TRANSLATION_AUDIT_WEB_DIST", None)
        else:
            monkey.environ["TRANSLATION_AUDIT_WEB_DIST"] = old
