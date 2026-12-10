from __future__ import annotations

from pathlib import Path

import pytest

from translation_audit.config import AppConfig


@pytest.fixture()
def config(tmp_path: Path) -> AppConfig:
    config = AppConfig.load()
    config.raw["workspace_root"] = str(tmp_path / "workspace")
    return config
