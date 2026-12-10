"""Shared Stage 11 test helpers (synthetic project, alignment, fake provider)."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from tests.helpers import build_basic_pair
from translation_audit.audit.response_validator import ResponseValidator
from translation_audit.audit.run_service import RunService
from translation_audit.audit.worker import LocalWorker
from translation_audit.config import AppConfig
from translation_audit.prompts.registry import PromptRegistry
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.providers.models import (
    ProviderCreateConfig,
    ProviderTestResult,
    ProviderUsage,
)
from translation_audit.providers.openai_compatible import ProviderResult
from translation_audit.providers.registry import ProviderRegistry
from translation_audit.providers.service import ProviderService
from translation_audit.services.alignment_service import AlignmentService
from translation_audit.services.extraction_service import ExtractionService
from translation_audit.services.import_service import ImportService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.runtime import RuntimeConfig


@dataclass
class Stage11Env:
    config: RuntimeConfig
    projects: ProjectService
    project_id: str
    alignment: AlignmentService
    source_chapter: dict[str, Any]
    target_chapter: dict[str, Any]
    book_dir: Path

    @property
    def source_paragraphs(self) -> list[dict[str, Any]]:
        return list(self.source_chapter.get("paragraphs", []))

    @property
    def target_paragraphs(self) -> list[dict[str, Any]]:
        return list(self.target_chapter.get("paragraphs", []))

    def close(self) -> None:
        self.projects.close()


def make_env(tmp_path: Path) -> Stage11Env:
    data_dir = tmp_path / "data"
    book_dir = tmp_path / "book"
    (book_dir / "input").mkdir(parents=True)
    (book_dir / "alignment" / "paragraphs").mkdir(parents=True)
    source, target = build_basic_pair(tmp_path)
    shutil.copyfile(source, book_dir / "input" / "source.epub")
    shutil.copyfile(target, book_dir / "input" / "target.epub")
    config = RuntimeConfig(data_dir=data_dir, api_token="test-token")
    projects = ProjectService(config)
    try:
        project_id = projects.create_project(
            "Stage 11 Synthetic", source_language="en", target_language="zh"
        )["project_id"]
        imports = ImportService(config, projects)
        imports.import_file(project_id, "source", source)
        imports.import_file(project_id, "target", target)
        extraction = ExtractionService(config, projects)
        extraction.extract(project_id)
        source_payload = extraction.load_extracted(project_id, "source")
        target_payload = extraction.load_extracted(project_id, "target")
        source_chapter = source_payload["chapters"][0]
        target_chapter = target_payload["chapters"][0]
        groups = []
        count = min(len(source_chapter["paragraphs"]), len(target_chapter["paragraphs"]))
        for index in range(count):
            groups.append(
                {
                    "alignment_id": f"AL_CH001_{index + 1:04d}",
                    "source_paragraph_ids": [
                        source_chapter["paragraphs"][index]["paragraph_id"]
                    ],
                    "target_paragraph_ids": [
                        target_chapter["paragraphs"][index]["paragraph_id"]
                    ],
                    "status": "HIGH",
                    "method": "SYNTHETIC_TEST",
                    "confidence": 0.9,
                    "needs_agent_alignment": False,
                }
            )
        chapters = {
            "schema_version": "1.0.0",
            "book_id": "TEST_BOOK",
            "groups": [
                {
                    "chapter_id": "CH001",
                    "source_chapter_ids": [source_chapter["chapter_id"]],
                    "target_chapter_ids": [target_chapter["chapter_id"]],
                    "status": "HIGH",
                    "relation": "ONE_TO_ONE",
                }
            ],
            "warnings": [],
        }
        alignment_payload = {
            "schema_version": "1.0.0",
            "chapter_id": "CH001",
            "source_chapter_ids": [source_chapter["chapter_id"]],
            "target_chapter_ids": [target_chapter["chapter_id"]],
            "source_paragraph_count": len(source_chapter["paragraphs"]),
            "target_paragraph_count": len(target_chapter["paragraphs"]),
            "matched_group_count": len(groups),
            "groups": groups,
            "warnings": [],
        }
        (book_dir / "alignment" / "chapters.json").write_text(
            json.dumps(chapters, ensure_ascii=False), encoding="utf-8"
        )
        (book_dir / "alignment" / "paragraphs" / "CH001.json").write_text(
            json.dumps(alignment_payload, ensure_ascii=False), encoding="utf-8"
        )
        alignment = AlignmentService(config, projects)
        alignment.import_from_book_dir(project_id, book_dir)
        return Stage11Env(
            config=config,
            projects=projects,
            project_id=project_id,
            alignment=alignment,
            source_chapter=source_chapter,
            target_chapter=target_chapter,
            book_dir=book_dir,
        )
    except Exception:
        projects.close()
        raise


class FakeProvider:
    def __init__(
        self,
        content: str | Callable[[list[dict[str, str]]], str] | None = None,
        *,
        failures: int = 0,
    ) -> None:
        self.content = content
        self.failures = failures
        self.calls: list[list[dict[str, str]]] = []
        self.closed = False

    def chat(self, messages: list[dict[str, str]], *, response_format=None):
        self.calls.append(messages)
        if self.failures > 0:
            self.failures -= 1
            from translation_audit.providers.errors import ProviderConnectionError

            raise ProviderConnectionError("synthetic transitory failure")
        content = self.content(messages) if callable(self.content) else self.content
        if content is None:
            raise AssertionError("FakeProvider has no content")
        return ProviderResult(
            content=content,
            model="fake-model",
            usage=ProviderUsage(
                input_tokens=10,
                output_tokens=5,
                total_tokens=15,
                usage_available=True,
            ),
            raw_response={"fake": True, "messages": len(messages)},
            latency_ms=1.0,
        )

    def test_connection(self) -> ProviderTestResult:
        return ProviderTestResult(ok=True, message="fake connection", model="fake-model")

    def close(self) -> None:
        self.closed = True


def valid_response(
    source_paragraph: dict[str, Any],
    target_paragraph: dict[str, Any],
    *,
    issue_id: str = "ISS_TASK_CH001_TEST_0001",
) -> str:
    issue = {
        "issue_id": issue_id,
        "category": "SEMANTIC_ACCURACY",
        "subtype": "MISINTERPRETATION",
        "severity": 2,
        "confidence": 0.8,
        "source_evidence": {
            "paragraph_id": source_paragraph["paragraph_id"],
            "quote": source_paragraph["normalized_text"],
            "status": "PRESENT",
        },
        "target_evidence": {
            "paragraph_id": target_paragraph["paragraph_id"],
            "quote": target_paragraph["normalized_text"],
            "status": "PRESENT",
        },
        "description": "合成测试问题：译文存在语义偏差。",
        "semantic_difference": "原文与译文在此处的语义重点不同。",
        "suggested_revision": "合成参考修订。",
        "intent_assessment": {"level": "NONE", "rationale": "仅根据文本差异，不推断译者动机。"},
        "verification": {
            "self_check": "已对照所引段落核对。",
            "evidence_complete": True,
            "notes": [],
        },
        "tags": [],
    }
    return json.dumps(
        {
            "issues": [issue],
            "chapter_summary": {
                "overall_assessment": "合成范围已检查。",
                "notes": [],
            },
            "notes": [],
        },
        ensure_ascii=False,
    )


def make_provider_service(env: Stage11Env, fake: FakeProvider) -> ProviderService:
    registry = ProviderRegistry()
    registry.register("OPENAI_COMPATIBLE", lambda config, api_key: fake)
    registry.register("OPENAI_CHAT", lambda config, api_key: fake)
    service = ProviderService(
        env.projects.app_db,
        env.config.data_dir,
        credentials=MemoryCredentialStore(),
        registry=registry,
    )
    service.create(
        ProviderCreateConfig(
            name="Fake Provider",
            base_url="http://fake.invalid/v1",
            model="fake-model",
            api_key="sk-test-secret",
        )
    )
    return service


def make_run_service(
    env: Stage11Env, fake: FakeProvider
) -> tuple[ProviderService, RunService, LocalWorker, dict[str, Any]]:
    providers = make_provider_service(env, fake)
    provider = providers.list()[0]
    runs = RunService(
        env.config,
        env.projects,
        providers,
        PromptRegistry(),
        env.alignment,
        ResponseValidator(AppConfig.load()),
    )
    worker = LocalWorker(runs)
    runs.attach_worker(worker)
    return providers, runs, worker, provider


__all__ = [
    "FakeProvider",
    "Stage11Env",
    "make_env",
    "make_provider_service",
    "make_run_service",
    "valid_response",
]
