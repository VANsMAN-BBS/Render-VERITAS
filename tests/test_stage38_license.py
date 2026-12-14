"""Stage 38: repository license consistency checks."""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENSE = ROOT / "LICENSE"

# SHA-256 of the official GNU AGPL-3.0 text from https://www.gnu.org/licenses/agpl-3.0.txt
OFFICIAL_AGPL3_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"


def test_license_file_is_official_agpl3_text() -> None:
    data = LICENSE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == OFFICIAL_AGPL3_SHA256
    text = data.decode("utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in text
    assert "Version 3, 19 November 2007" in text
    assert "END OF TERMS AND CONDITIONS" in text
    # Every numbered section 0-17 is present.
    sections = {int(match) for match in re.findall(r"^\s*(\d+)\.\s", text, re.M)}
    assert set(range(0, 18)).issubset(sections)
    # The replaced MIT text must not remain.
    assert "Permission is hereby granted, free of charge" not in text


def test_pyproject_and_readme_declare_agpl3_only() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "AGPL-3.0-only"
    assert any(
        classifier == "License :: OSI Approved :: GNU Affero General Public License v3"
        for classifier in project.get("classifiers", [])
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "AGPL-3.0-only" in readme
    assert "LICENSE_CONFIRMATION_REQUIRED" not in readme
