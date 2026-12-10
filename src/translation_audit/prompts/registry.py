"""Prompt registry and strict renderer."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..services.errors import ServiceError


class PromptError(ServiceError):
    code = "PROMPT_ERROR"
    status_code = 400


_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    configured = os.environ.get("TAUDIT_PROMPT_DIR")
    if configured:
        roots.append(Path(configured).expanduser())
    roots.append(Path(__file__).resolve().parents[3] / "prompts")
    roots.append(Path.cwd() / "prompts")
    roots.append(Path(sys.prefix) / "share" / "translation_audit" / "prompts")
    return roots


def find_prompt_root() -> Path:
    for root in _candidate_roots():
        if (root / "registry.json").is_file():
            return root.resolve()
    raise PromptError("prompts/registry.json could not be located")


@dataclass(frozen=True)
class PromptDefinition:
    prompt_id: str
    version: str
    name: str
    description: str
    template_file: str
    output_schema: str
    categories: list[str]
    created_at: str
    status: str
    template_text: str
    template_sha256: str

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        payload = {
            "prompt_id": self.prompt_id,
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "template_file": self.template_file,
            "output_schema": self.output_schema,
            "categories": list(self.categories),
            "created_at": self.created_at,
            "status": self.status,
            "template_sha256": self.template_sha256,
        }
        if include_content:
            payload["template_text"] = self.template_text
        return payload


@dataclass(frozen=True)
class RenderedPrompt:
    prompt_id: str
    version: str
    template_sha256: str
    content: str
    content_sha256: str
    variables: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_id,
            "version": self.version,
            "template_sha256": self.template_sha256,
            "content_sha256": self.content_sha256,
            "variables": list(self.variables),
        }


class PromptRegistry:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).resolve() if root else find_prompt_root()
        self._definitions: dict[tuple[str, str], PromptDefinition] = {}
        self._load()

    def _load(self) -> None:
        registry_path = self.root / "registry.json"
        if not registry_path.is_file():
            raise PromptError("prompt registry is missing")
        try:
            payload = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PromptError(f"cannot read prompt registry: {exc}") from exc
        for item in payload.get("prompts", []):
            template_path = self.root / str(item["template_file"])
            if not template_path.is_file():
                raise PromptError(f"prompt template not found: {item['template_file']}")
            text = template_path.read_text(encoding="utf-8")
            definition = PromptDefinition(
                prompt_id=str(item["prompt_id"]),
                version=str(item["version"]),
                name=str(item.get("name", item["prompt_id"])),
                description=str(item.get("description", "")),
                template_file=str(item["template_file"]),
                output_schema=str(item.get("output_schema", "")),
                categories=list(item.get("categories", [])),
                created_at=str(item.get("created_at", "")),
                status=str(item.get("status", "ACTIVE")),
                template_text=text,
                template_sha256=sha256_text(text),
            )
            self._definitions[(definition.prompt_id, definition.version)] = definition

    def list(self) -> list[PromptDefinition]:
        return sorted(
            self._definitions.values(),
            key=lambda item: (item.prompt_id, item.version),
        )

    def get(self, prompt_id: str, version: str | None = None) -> PromptDefinition:
        if version:
            definition = self._definitions.get((prompt_id, version))
        else:
            candidates = [
                item for (pid, _version), item in self._definitions.items() if pid == prompt_id
            ]
            definition = sorted(candidates, key=lambda item: item.version)[-1] if candidates else None
        if definition is None:
            raise PromptError(f"prompt not found: {prompt_id} {version or '(latest)'}")
        return definition

    def render(
        self,
        prompt_id: str,
        variables: dict[str, Any],
        *,
        version: str | None = None,
    ) -> RenderedPrompt:
        definition = self.get(prompt_id, version)
        missing = sorted(
            {
                match.group(1)
                for match in _PLACEHOLDER_RE.finditer(definition.template_text)
                if match.group(1) not in variables
            }
        )
        if missing:
            raise PromptError(
                f"prompt render is missing variables: {', '.join(missing)}"
            )
        rendered = _PLACEHOLDER_RE.sub(
            lambda match: str(variables[match.group(1)]), definition.template_text
        )
        if _PLACEHOLDER_RE.search(rendered):
            raise PromptError("prompt render left an unresolved placeholder")
        return RenderedPrompt(
            prompt_id=definition.prompt_id,
            version=definition.version,
            template_sha256=definition.template_sha256,
            content=rendered,
            content_sha256=sha256_text(rendered),
            variables={key: str(value) for key, value in variables.items()},
        )


__all__ = [
    "PromptDefinition",
    "PromptError",
    "PromptRegistry",
    "RenderedPrompt",
    "find_prompt_root",
    "sha256_text",
]
