"""Versioned Provider presets and model capability catalog."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from .models import ProviderModelInfo, ProviderPreset


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    configured = os.environ.get("TAUDIT_PROVIDER_PRESET_DIR")
    if configured:
        roots.append(Path(configured).expanduser())
    roots.append(Path(__file__).resolve().parents[3] / "config")
    roots.append(Path.cwd() / "config")
    roots.append(Path(sys.prefix) / "share" / "translation_audit" / "config")
    return roots


def find_preset_file() -> Path:
    for root in _candidate_roots():
        candidate = root / "provider_presets.json"
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError("provider_presets.json could not be located")


class ProviderCatalog:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else find_preset_file()
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.schema_version = str(payload.get("schema_version", "1.0.0"))
        self.catalog_version = str(payload.get("catalog_version", "UNKNOWN"))
        self.source_urls = list(payload.get("source_urls", []))
        self._presets: dict[str, ProviderPreset] = {}
        for item in payload.get("presets", []):
            preset = ProviderPreset.model_validate(item)
            self._presets[preset.preset_id] = preset

    @property
    def presets(self) -> list[ProviderPreset]:
        return sorted(
            self._presets.values(),
            key=lambda item: (
                0 if item.preset_id == "OPENCODE_GO" else 1,
                item.name.lower(),
            ),
        )

    def get(self, preset_id: str) -> ProviderPreset:
        key = preset_id.upper()
        if key not in self._presets:
            raise KeyError(f"provider preset not found: {preset_id}")
        return self._presets[key]

    def models_for_kind(self, provider_kind: str) -> list[ProviderModelInfo]:
        for preset in self._presets.values():
            if preset.provider_kind == provider_kind:
                return list(preset.models)
        return []

    def payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "catalog_version": self.catalog_version,
            "source_urls": list(self.source_urls),
            "presets": [item.model_dump() for item in self.presets],
        }


__all__ = ["ProviderCatalog", "find_preset_file"]
