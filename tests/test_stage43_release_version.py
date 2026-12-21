"""Stage 43: Beta.4 product version consistency checks."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from translation_audit import PRODUCT_VERSION, __version__
from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.services.runtime import RuntimeConfig

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PRODUCT_VERSION = "0.1.0-beta.4"


def test_product_and_internal_versions_have_documented_layers(tmp_path: Path) -> None:
    assert EXPECTED_PRODUCT_VERSION == "0.1.0-beta.4"
    assert PRODUCT_VERSION == EXPECTED_PRODUCT_VERSION
    # Python package and frontend/API internal versions intentionally differ
    # from the marketing/product version and must not be bumped together.
    assert __version__ == "0.1.0"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == "0.1.0"
    assert pyproject["project"]["license"] == "AGPL-3.0-only"

    package_json = (ROOT / "apps" / "web" / "package.json").read_text(encoding="utf-8")
    assert re.search(r'"version"\s*:\s*"0\.2\.0"', package_json)

    frontend_version = (ROOT / "apps" / "web" / "src" / "version.ts").read_text(
        encoding="utf-8"
    )
    assert f'PRODUCT_VERSION = "{EXPECTED_PRODUCT_VERSION}"' in frontend_version
    assert 'PRODUCT_VERSION = "0.1.0-beta.3"' not in frontend_version

    runtime = RuntimeConfig(data_dir=tmp_path / "version-data", api_token="test-token")
    assert runtime.app_version == "0.2.0"
    assert runtime.product_version == EXPECTED_PRODUCT_VERSION

    python_init = (ROOT / "src" / "translation_audit" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert f'PRODUCT_VERSION = "{EXPECTED_PRODUCT_VERSION}"' in python_init
    assert 'PRODUCT_VERSION = "0.1.0-beta.3"' not in python_init


def test_public_docs_describe_beta4_as_current_and_keep_beta3_history() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "v0.1.0-beta.4" in readme
    assert "当前测试发行版为 `v0.1.0-beta.4`" in readme
    assert "`v0.1.0-beta.3` 已发布" in readme
    assert "产品发行标签为 `v0.1.0-beta.4`" in readme
    assert "当前测试发行版为 `v0.1.0-beta.3`" not in readme
    assert "产品发行标签为 `v0.1.0-beta.3`" not in readme
    assert "LICENSE_CONFIRMATION_REQUIRED" not in readme

    privacy = (ROOT / "docs" / "PUBLICATION_AND_PRIVACY.md").read_text(encoding="utf-8")
    assert "`v0.1.0-beta.4` is the current product version" in privacy
    assert "beta.3 is the current product version" not in privacy


def test_health_endpoint_reports_beta4_product_version_and_keeps_internal_version(
    tmp_path: Path,
) -> None:
    runtime = RuntimeConfig(data_dir=tmp_path / "stage43-version-data", api_token="test-token")
    app = create_app(runtime_config=runtime, credential_store=MemoryCredentialStore())
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["product_version"] == EXPECTED_PRODUCT_VERSION
    # `version` remains the backend API/runtime version, not the product tag.
    assert payload["version"] == "0.2.0"
    assert payload["app_db_ready"] is True
