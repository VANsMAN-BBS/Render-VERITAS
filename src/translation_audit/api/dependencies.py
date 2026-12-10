"""Service container and loopback authentication for the local API."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from typing import Any

from fastapi import Header, Request

from ..config import AppConfig
from ..services.alignment_service import AlignmentService
from ..services.alignment_editor_service import AlignmentEditorService
from ..services.ai_alignment_service import AiAlignmentService
from ..services.anomaly_window_service import AnomalyWindowService
from ..services.errors import AuthenticationError
from ..services.event_log import configure_event_log, log_event
from ..services.extraction_service import ExtractionService
from ..services.extraction_version_service import ExtractionVersionService
from ..services.import_service import ImportService
from ..services.local_recovery_service import LocalRecoveryService
from ..services.project_service import ProjectService
from ..services.recovery_changeset_service import RecoveryChangesetService
from ..services.report_dataset_service import ReportDatasetService
from ..services.review_batch_service import ReviewBatchService
from ..services.rule_alignment_service import RuleAlignmentService
from ..services.runtime import RuntimeConfig
from ..audit.response_validator import ResponseValidator
from ..audit.run_service import RunService
from ..audit.worker import LocalWorker
from ..prompts.registry import PromptRegistry
from ..providers.credentials import CredentialStore
from ..providers.service import ProviderService


@dataclass
class ServiceContainer:
    config: RuntimeConfig
    app_config: AppConfig
    projects: ProjectService
    imports: ImportService
    extraction: ExtractionService
    extraction_versions: ExtractionVersionService
    report_dataset: ReportDatasetService | None
    alignment: AlignmentService
    alignment_editor: AlignmentEditorService
    anomaly_windows: AnomalyWindowService
    local_recovery: LocalRecoveryService
    recovery_changesets: RecoveryChangesetService
    rule_alignment: RuleAlignmentService
    providers: ProviderService
    prompts: PromptRegistry
    ai_alignment: AiAlignmentService
    runs: RunService
    review_batches: ReviewBatchService
    worker: LocalWorker

    @classmethod
    def build(
        cls,
        config: RuntimeConfig | None = None,
        app_config: AppConfig | None = None,
        *,
        credential_store: CredentialStore | None = None,
    ) -> "ServiceContainer":
        runtime = (config or RuntimeConfig.from_env()).ensure()
        configure_event_log(runtime.data_dir)
        log_event(
            "INFO",
            "service.startup",
            "Service container initialized",
            stage="service",
            details={"data_dir": str(runtime.data_dir), "version": runtime.app_version},
        )
        config_obj = app_config or AppConfig.load()
        projects = ProjectService(runtime)
        imports = ImportService(runtime, projects, config_obj)
        extraction = ExtractionService(runtime, projects, config_obj)
        extraction_versions = ExtractionVersionService(
            runtime, projects, extraction, config_obj
        )
        report_dataset = None
        if runtime.stage8_data_dir is not None:
            report_dataset = ReportDatasetService(runtime.stage8_data_dir)
        alignment = AlignmentService(runtime, projects)
        alignment_editor = AlignmentEditorService(runtime, projects, extraction, config_obj)
        anomaly_windows = AnomalyWindowService(
            runtime,
            projects,
            allowed_project_ids={
                os.environ.get(
                    "TRANSLATION_AUDIT_PHASE_C_PROJECT_ID", "PRJ_7c2bfa6963a0"
                )
            }
            | {
                item.strip()
                for item in os.environ.get(
                    "TRANSLATION_AUDIT_PHASE_G_PROJECT_ID", ""
                ).split(",")
                if item.strip()
            },
        )
        rule_alignment = RuleAlignmentService(runtime, projects, extraction, config_obj)
        providers = ProviderService(
            projects.app_db,
            runtime.data_dir,
            credentials=credential_store,
        )
        prompts = PromptRegistry()
        phase_e_projects = {
            item.strip()
            for item in os.environ.get(
                "TRANSLATION_AUDIT_PHASE_E_PROJECT_ID", ""
            ).split(",")
            if item.strip()
        }
        phase_g_projects = {
            item.strip()
            for item in os.environ.get(
                "TRANSLATION_AUDIT_PHASE_G_PROJECT_ID", ""
            ).split(",")
            if item.strip()
        }
        recovery_changesets = RecoveryChangesetService(
            runtime,
            projects,
            extraction,
            alignment_editor,
            allowed_project_ids=phase_e_projects,
            live_test_project_ids=phase_g_projects,
        )
        phase_d_projects = {
            os.environ.get(
                "TRANSLATION_AUDIT_PHASE_D_PROJECT_ID", "PRJ_7c2bfa6963a0"
            )
        } | phase_g_projects
        local_recovery = LocalRecoveryService(
            runtime,
            projects,
            anomaly_windows,
            allowed_project_ids=phase_d_projects,
            prompt_registry=prompts,
            providers=providers,
            live_project_ids=phase_g_projects,
        )
        validator = ResponseValidator(config_obj)
        ai_alignment = AiAlignmentService(
            runtime,
            projects,
            extraction,
            providers,
            prompts,
            config_obj,
            alignment_editor=alignment_editor,
        )
        runs = RunService(
            runtime,
            projects,
            providers,
            prompts,
            alignment,
            validator,
            app_config=config_obj,
        )
        worker = LocalWorker(runs)
        runs.attach_worker(worker)
        runs.recover_incomplete()
        review_batches = ReviewBatchService(runtime, projects, runs, alignment)
        return cls(
            config=runtime,
            app_config=config_obj,
            projects=projects,
            imports=imports,
            extraction=extraction,
            extraction_versions=extraction_versions,
            report_dataset=report_dataset,
            alignment=alignment,
            alignment_editor=alignment_editor,
            anomaly_windows=anomaly_windows,
            local_recovery=local_recovery,
            recovery_changesets=recovery_changesets,
            rule_alignment=rule_alignment,
            providers=providers,
            prompts=prompts,
            ai_alignment=ai_alignment,
            runs=runs,
            review_batches=review_batches,
            worker=worker,
        )

    def start(self) -> None:
        self.worker.start()

    def close(self) -> None:
        self.worker.stop()
        self.ai_alignment.stop()
        self.projects.close()


def get_container(request: Request) -> ServiceContainer:
    return request.app.state.container


async def require_token(
    request: Request,
    x_translation_audit_token: str | None = Header(default=None),
) -> None:
    container: ServiceContainer = request.app.state.container
    expected = container.config.api_token
    if not x_translation_audit_token or not secrets.compare_digest(
        x_translation_audit_token, expected
    ):
        raise AuthenticationError("missing or invalid local API token")


__all__ = ["ServiceContainer", "get_container", "require_token"]
