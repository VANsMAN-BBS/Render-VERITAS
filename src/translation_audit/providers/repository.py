"""SQLite-backed provider configuration repository."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from threading import RLock
from typing import Any

from ..services.storage import AppDatabase


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ProviderRepository:
    def __init__(self, app_db: AppDatabase) -> None:
        self.db = app_db
        self._lock = RLock()

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        with self._lock, self.db.connection:
            self.db.connection.execute(
                """
                INSERT INTO providers(
                    provider_id, name, provider_type, provider_kind, protocol,
                    base_url, model, temperature, top_p, max_output_tokens,
                    timeout_seconds, input_cost_per_million,
                    output_cost_per_million, credential_ref, session_id,
                    model_metadata_json, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["provider_id"],
                    record["name"],
                    record["provider_type"],
                    record.get("provider_kind", "CUSTOM_OPENAI"),
                    record.get("protocol", "OPENAI_CHAT"),
                    record["base_url"],
                    record["model"],
                    float(record["temperature"]),
                    record.get("top_p"),
                    int(record["max_output_tokens"]),
                    float(record["timeout_seconds"]),
                    record.get("input_cost_per_million"),
                    record.get("output_cost_per_million"),
                    record.get("credential_ref"),
                    record.get("session_id"),
                    json.dumps(record.get("model_metadata", {}), ensure_ascii=False),
                    1 if record.get("enabled", True) else 0,
                    now,
                    now,
                ),
            )
        return self.get(record["provider_id"])  # type: ignore[return-value]

    def get(self, provider_id: str) -> dict[str, Any] | None:
        row = self.db.connection.execute(
            "SELECT * FROM providers WHERE provider_id = ?", (provider_id,)
        ).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.db.connection.execute(
                "SELECT * FROM providers ORDER BY updated_at DESC, provider_id"
            ).fetchall()
        ]

    def update(self, provider_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "provider_type",
            "provider_kind",
            "protocol",
            "base_url",
            "model",
            "temperature",
            "top_p",
            "max_output_tokens",
            "timeout_seconds",
            "input_cost_per_million",
            "output_cost_per_million",
            "credential_ref",
            "session_id",
            "model_metadata_json",
            "enabled",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if "model_metadata" in fields:
            updates["model_metadata_json"] = json.dumps(fields["model_metadata"], ensure_ascii=False)
        if "enabled" in updates:
            updates["enabled"] = 1 if updates["enabled"] else 0
        if not updates:
            return self.get(provider_id)
        updates["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [provider_id]
        with self._lock, self.db.connection:
            cursor = self.db.connection.execute(
                f"UPDATE providers SET {assignments} WHERE provider_id = ?", values
            )
        if cursor.rowcount == 0:
            return None
        return self.get(provider_id)

    def delete(self, provider_id: str) -> bool:
        with self._lock, self.db.connection:
            cursor = self.db.connection.execute(
                "DELETE FROM providers WHERE provider_id = ?", (provider_id,)
            )
        return cursor.rowcount > 0

    def set_test_status(self, provider_id: str, status: str, message: str) -> None:
        now = _now()
        with self._lock, self.db.connection:
            self.db.connection.execute(
                "UPDATE providers SET last_test_at = ?, last_test_status = ?, "
                "last_test_message = ?, updated_at = ? WHERE provider_id = ?",
                (now, status, message[:500], now, provider_id),
            )


__all__ = ["ProviderRepository"]
