"""Additive SQLite index for v2 alignment data.

The legacy ``chapters`` and ``events`` tables are not changed. v2 tables are
created with ``CREATE TABLE IF NOT EXISTS`` and can be rebuilt from JSON v2
artifacts. SQLite remains an internal index; agents never access it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..utils.paths import ensure_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS alignment_runs (
    alignment_run_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    engine TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    target_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    manifest_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS semantic_blocks (
    block_id TEXT PRIMARY KEY,
    alignment_run_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    side TEXT NOT NULL,
    region TEXT NOT NULL,
    structure_id TEXT,
    ordinal INTEGER NOT NULL,
    token_estimate INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alignment_tasks (
    task_id TEXT PRIMARY KEY,
    alignment_run_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    status TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    output_sha256 TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alignment_relations (
    alignment_id TEXT PRIMARY KEY,
    alignment_run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    source_block_ids_json TEXT NOT NULL,
    target_block_ids_json TEXT NOT NULL,
    source_paragraph_ids_json TEXT NOT NULL,
    target_paragraph_ids_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paragraph_links (
    alignment_run_id TEXT NOT NULL,
    source_paragraph_id TEXT NOT NULL,
    target_paragraph_id TEXT NOT NULL,
    alignment_id TEXT NOT NULL,
    mapping_status TEXT NOT NULL,
    PRIMARY KEY (alignment_run_id, source_paragraph_id, target_paragraph_id)
);

CREATE TABLE IF NOT EXISTS alignment_validation_runs (
    validation_id TEXT PRIMARY KEY,
    alignment_run_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    status TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    errors_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class V2State:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        ensure_dir(self.db_path.parent)
        self.connection = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(_SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "V2State":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def upsert_run(self, manifest: dict[str, Any]) -> None:
        required = {"alignment_run_id", "book_id", "engine", "engine_version", "status", "created_at"}
        missing = required - set(manifest)
        if missing:
            raise ValueError(f"alignment run missing fields: {sorted(missing)}")
        self.connection.execute(
            """
            INSERT INTO alignment_runs (
                alignment_run_id, book_id, engine, engine_version, config_hash,
                source_sha256, target_sha256, status, created_at, completed_at, manifest_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(alignment_run_id) DO UPDATE SET
                status=excluded.status,
                completed_at=excluded.completed_at,
                manifest_json=excluded.manifest_json
            """,
            (
                manifest["alignment_run_id"],
                manifest["book_id"],
                manifest["engine"],
                manifest["engine_version"],
                manifest.get("config_hash", ""),
                manifest.get("source_sha256", ""),
                manifest.get("target_sha256", ""),
                manifest["status"],
                manifest["created_at"],
                manifest.get("completed_at"),
                json.dumps(manifest, ensure_ascii=False),
            ),
        )
        self.connection.commit()

    def upsert_block(self, run_id: str, block: dict[str, Any], payload_sha256: str) -> None:
        self.connection.execute(
            """
            INSERT INTO semantic_blocks (
                block_id, alignment_run_id, book_id, chapter_id, side, region,
                structure_id, ordinal, token_estimate, payload_json, payload_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(block_id) DO UPDATE SET
                payload_json=excluded.payload_json,
                payload_sha256=excluded.payload_sha256,
                token_estimate=excluded.token_estimate
            """,
            (
                block["block_id"],
                run_id,
                block["book_id"],
                block["chapter_id"],
                block["side"],
                block["region"],
                block["content_structure"].get("structure_id"),
                block["block_ordinal"],
                block["token_estimate"],
                json.dumps(block, ensure_ascii=False),
                payload_sha256,
            ),
        )

    def commit(self) -> None:
        self.connection.commit()

    def upsert_task(self, run_id: str, task: dict[str, Any], input_sha256: str) -> None:
        self.connection.execute(
            """
            INSERT INTO alignment_tasks (
                task_id, alignment_run_id, chapter_id, window_id, status,
                input_sha256, output_sha256, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                status=excluded.status,
                input_sha256=excluded.input_sha256,
                output_sha256=excluded.output_sha256,
                updated_at=excluded.updated_at
            """,
            (
                task["task_id"],
                run_id,
                task["chapter_id"],
                task["window_id"],
                task["status"],
                input_sha256,
                task.get("output_sha256"),
                task["created_at"],
            ),
        )
        self.connection.commit()

    def replace_run_relations(
        self,
        run_id: str,
        relations: list[dict[str, Any]],
        links: list[dict[str, Any]],
    ) -> None:
        """Replace the v2 relation/link index for one complete run."""

        self.connection.execute(
            "DELETE FROM alignment_relations WHERE alignment_run_id=?", (run_id,)
        )
        self.connection.execute(
            "DELETE FROM paragraph_links WHERE alignment_run_id=?", (run_id,)
        )
        for relation in relations:
            # Qualify the primary key with the run ID so two runs that reuse the
            # same deterministic alignment_id can coexist. The JSON payload keeps
            # the original agent-facing alignment_id.
            db_alignment_id = f"{run_id}:{relation['alignment_id']}"
            self.connection.execute(
                """
                INSERT INTO alignment_relations (
                    alignment_id, alignment_run_id, task_id, chapter_id,
                    relation_type, validation_status, source_block_ids_json,
                    target_block_ids_json, source_paragraph_ids_json,
                    target_paragraph_ids_json, payload_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    db_alignment_id,
                    run_id,
                    relation.get("task_id", ""),
                    relation.get("chapter_id", ""),
                    relation["relation_type"],
                    relation.get("validation_status", "UNKNOWN"),
                    json.dumps(relation.get("source_block_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("target_block_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("source_paragraph_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("target_paragraph_ids", []), ensure_ascii=False),
                    json.dumps(relation, ensure_ascii=False),
                    relation.get("updated_at", ""),
                ),
            )
        for link in links:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO paragraph_links (
                    alignment_run_id, source_paragraph_id, target_paragraph_id,
                    alignment_id, mapping_status
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    link["source_paragraph_id"],
                    link["target_paragraph_id"],
                    f"{run_id}:{link['alignment_id']}",
                    link.get("mapping_status", "MATCHED"),
                ),
            )
        self.connection.commit()

    def replace_relations(
        self,
        run_id: str,
        chapter_id: str,
        relations: list[dict[str, Any]],
        links: list[dict[str, Any]],
    ) -> None:
        """Backward-compatible chapter replacement (legacy v2 helper)."""

        self.connection.execute(
            "DELETE FROM alignment_relations WHERE alignment_run_id=? AND chapter_id=?",
            (run_id, chapter_id),
        )
        self.connection.execute(
            "DELETE FROM paragraph_links WHERE alignment_run_id=?", (run_id,)
        )
        for relation in relations:
            self.connection.execute(
                """
                INSERT INTO alignment_relations (
                    alignment_id, alignment_run_id, task_id, chapter_id,
                    relation_type, validation_status, source_block_ids_json,
                    target_block_ids_json, source_paragraph_ids_json,
                    target_paragraph_ids_json, payload_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    relation["alignment_id"],
                    run_id,
                    relation.get("task_id", ""),
                    chapter_id,
                    relation["relation_type"],
                    relation.get("validation_status", "UNKNOWN"),
                    json.dumps(relation.get("source_block_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("target_block_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("source_paragraph_ids", []), ensure_ascii=False),
                    json.dumps(relation.get("target_paragraph_ids", []), ensure_ascii=False),
                    json.dumps(relation, ensure_ascii=False),
                    relation.get("updated_at", ""),
                ),
            )
        for link in links:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO paragraph_links (
                    alignment_run_id, source_paragraph_id, target_paragraph_id,
                    alignment_id, mapping_status
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    link["source_paragraph_id"],
                    link["target_paragraph_id"],
                    link["alignment_id"],
                    link.get("mapping_status", "MATCHED"),
                ),
            )
        self.connection.commit()

    def record_validation(self, validation: dict[str, Any]) -> None:
        validation_id = (
            f"{validation['alignment_run_id']}:{validation['chapter_id']}"
        )
        self.connection.execute(
            """
            INSERT OR REPLACE INTO alignment_validation_runs (
                validation_id, alignment_run_id, book_id, chapter_id,
                status, coverage_json, errors_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                validation_id,
                validation["alignment_run_id"],
                validation["book_id"],
                validation["chapter_id"],
                validation["status"],
                json.dumps(validation.get("coverage", {}), ensure_ascii=False),
                json.dumps(validation.get("checks", {}), ensure_ascii=False),
                validation.get("generated_at", ""),
            ),
        )
        self.connection.commit()

    def counts(self) -> dict[str, int]:
        tables = (
            "alignment_runs",
            "semantic_blocks",
            "alignment_tasks",
            "alignment_relations",
            "paragraph_links",
            "alignment_validation_runs",
        )
        result = {}
        for table in tables:
            result[table] = int(self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return result
