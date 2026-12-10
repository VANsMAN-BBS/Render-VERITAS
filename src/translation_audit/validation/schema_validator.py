"""Local JSON Schema loading and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ..config import AppConfig


class SchemaValidationError(RuntimeError):
    """Raised when a schema file itself is invalid or missing."""


class SchemaValidator:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._cache: dict[str, Draft202012Validator] = {}

    def _load(self, schema_name: str) -> Draft202012Validator:
        if schema_name in self._cache:
            return self._cache[schema_name]
        if not schema_name.endswith(".json"):
            schema_name += ".schema.json"
        path = self.config.schema_dir / schema_name
        if not path.exists():
            raise SchemaValidationError(f"schema not found: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SchemaValidationError(f"invalid schema JSON {path}: {exc}") from exc
        try:
            Draft202012Validator.check_schema(payload)
        except SchemaError as exc:
            raise SchemaValidationError(f"invalid JSON Schema {path}: {exc}") from exc
        validator = Draft202012Validator(payload)
        self._cache[schema_name] = validator
        return validator

    def validate(self, instance: Any, schema_name: str) -> dict[str, Any]:
        validator = self._load(schema_name)
        errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.path))
        rendered = []
        for error in errors:
            rendered.append(
                {
                    "path": "/".join(str(part) for part in error.path),
                    "message": error.message,
                    "validator": error.validator,
                    "schema_path": "/".join(str(part) for part in error.schema_path),
                }
            )
        return {
            "valid": not rendered,
            "schema": str(self.config.schema_dir / schema_name),
            "error_count": len(rendered),
            "errors": rendered,
        }

    def validate_file(self, path: str | Path, schema_name: str) -> dict[str, Any]:
        try:
            text = Path(path).read_text(encoding="utf-8")
            instance = json.loads(text)
        except json.JSONDecodeError as exc:
            return {
                "valid": False,
                "schema": schema_name,
                "error_count": 1,
                "errors": [
                    {
                        "path": "",
                        "message": f"invalid JSON: {exc}",
                        "validator": "json",
                        "schema_path": "",
                    }
                ],
            }
        except OSError as exc:
            return {
                "valid": False,
                "schema": schema_name,
                "error_count": 1,
                "errors": [
                    {
                        "path": "",
                        "message": f"cannot read JSON file: {exc}",
                        "validator": "io",
                        "schema_path": "",
                    }
                ],
            }
        return self.validate(instance, schema_name)
