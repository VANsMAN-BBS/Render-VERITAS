"""Stage 12 workflow API tests: presets, alignment chapters and run estimate."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from tests.stage11_helpers import make_env

TOKEN = "test-token"
HEADERS = {"X-Translation-Audit-Token": TOKEN}


def test_provider_presets_alignment_and_estimate_endpoints(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    try:
        app = create_app(runtime_config=env.config, credential_store=MemoryCredentialStore())
        with TestClient(app) as client:
            presets = client.get("/api/providers/presets", headers=HEADERS)
            assert presets.status_code == 200
            payload = presets.json()
            assert any(item["preset_id"] == "OPENCODE_GO" for item in payload["presets"])
            go = next(item for item in payload["presets"] if item["preset_id"] == "OPENCODE_GO")
            assert "OPENAI_CHAT" in go["protocols"]
            assert "OPENAI_RESPONSES" in go["protocols"]
            assert go["catalog_version"]

            groups = client.get(
                f"/api/projects/{env.project_id}/alignment/chapters", headers=HEADERS
            )
            assert groups.status_code == 200, groups.text
            assert groups.json()["groups"][0]["chapter_id"] == "CH001"

            estimate = client.post(
                f"/api/projects/{env.project_id}/runs/estimate",
                headers=HEADERS,
                json={
                    "chapter_id": "CH001",
                    "prompt_id": "translation_audit.chapter_audit",
                    "prompt_version": "1.0.0",
                    "max_task_tokens": 500,
                },
            )
            assert estimate.status_code == 200, estimate.text
            body = estimate.json()
            assert body["source_paragraph_count"] == 3
            assert body["target_paragraph_count"] == 3
            assert body["task_count"] >= 1
            assert body["estimated_input_tokens"] > 0
            assert "sk-" not in json.dumps(body)
    finally:
        env.close()
