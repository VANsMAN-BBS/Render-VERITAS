"""Stage 42: FastAPI/uvicorn lifecycle, request-thread and restart validation."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from translation_audit.api.app import create_app
from translation_audit.providers.credentials import MemoryCredentialStore
from translation_audit.services.project_service import ProjectService
from translation_audit.services.runtime import RuntimeConfig


def _runtime(tmp_path: Path) -> RuntimeConfig:
    return RuntimeConfig(data_dir=tmp_path / "stage42_app_data", api_token="stage42-test-token").ensure()


def _headers() -> dict[str, str]:
    return {"X-Translation-Audit-Token": "stage42-test-token"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get_json(url: str, *, token: str | None = None) -> tuple[int, dict | list]:
    request = urllib.request.Request(url)
    if token:
        request.add_header("X-Translation-Audit-Token", token)
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _wait_started(server: uvicorn.Server, thread: threading.Thread, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.started:
            return
        if not thread.is_alive():
            raise AssertionError("uvicorn server thread exited before startup")
        time.sleep(0.03)
    raise AssertionError("uvicorn server did not start in time")


def _record_lifecycle_metrics(key: str, payload: dict) -> None:
    output = Path(__file__).resolve().parents[1] / "artifacts" / "stage42"
    output.mkdir(parents=True, exist_ok=True)
    path = output / "stage42_lifecycle_metrics.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data[key] = payload
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _wait_threads_gone(names: set[str], timeout: float = 8.0) -> list[str]:
    deadline = time.monotonic() + timeout
    remaining: list[str] = []
    while time.monotonic() < deadline:
        remaining = [t.name for t in threading.enumerate() if t.name in names and t.is_alive()]
        if not remaining:
            return []
        time.sleep(0.05)
    return remaining


def test_fastapi_lifespan_concurrent_request_threads_and_restart(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    app = create_app(runtime_config=runtime, credential_store=MemoryCredentialStore())
    app_db = None
    with TestClient(app) as client:
        created = client.post(
            "/api/projects",
            headers=_headers(),
            json={
                "name": "Stage 42 lifecycle project",
                "source_language": "en",
                "target_language": "zh-CN",
            },
        )
        assert created.status_code in {200, 201}, created.text
        project_id = created.json()["project_id"]
        container = app.state.container
        app_db = container.projects.app_db
        assert app_db._connection_stats()["closed_flag"] == 0

        def request_worker(index: int) -> list[int]:
            statuses: list[int] = []
            for step in range(12):
                response_one = client.get(
                    f"/api/projects/{project_id}", headers=_headers()
                )
                statuses.append(response_one.status_code)
                data_one = response_one.json()
                assert data_one["project_id"] == project_id
                assert data_one["name"] == "Stage 42 lifecycle project"
                response_list = client.get("/api/projects", headers=_headers())
                statuses.append(response_list.status_code)
                projects = response_list.json()
                assert any(item["project_id"] == project_id for item in projects)
                response_health = client.get("/api/health")
                statuses.append(response_health.status_code)
                assert response_health.json()["status"] == "ok"
            return statuses

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(request_worker, range(12)))
        assert all(status == 200 for group in results for status in group)

        # A background thread outside the request pool shares the same
        # service/AppDatabase but must receive its own SQLite connection.
        bg_result: dict[str, object] = {}

        def background_worker() -> None:
            project = container.projects.get_project(project_id)
            bg_result["project_name"] = project["name"]
            bg_result["connection_thread"] = threading.current_thread().name
            bg_result["created_count"] = app_db._connection_stats()["created"]

        bg_thread = threading.Thread(target=background_worker, name="stage42-bg-worker")
        bg_thread.start()
        bg_thread.join(timeout=10)
        assert bg_result["project_name"] == "Stage 42 lifecycle project"
        assert bg_result["connection_thread"] == "stage42-bg-worker"

        stats_running = app_db._connection_stats()
        assert stats_running["created"] >= 4
        assert stats_running["closed"] >= 1  # short-lived background thread
        assert stats_running["closed_flag"] == 0
        assert app_db._connection_stats()["open"] >= 1

    # Leaving TestClient invokes FastAPI lifespan shutdown -> container.close().
    deadline = time.monotonic() + 8.0
    final_stats = app_db._connection_stats()
    while app_db._connection_stats()["open"] and time.monotonic() < deadline:
        time.sleep(0.05)
        final_stats = app_db._connection_stats()
    assert final_stats["closed_flag"] == 1
    assert final_stats["open"] == 0, final_stats
    assert final_stats["registered"] == 0, final_stats
    assert final_stats["closed"] == final_stats["created"]
    with pytest.raises(Exception):
        _ = app_db.connection

    # Restart against the same isolated data directory after shutdown.
    app2 = create_app(runtime_config=runtime, credential_store=MemoryCredentialStore())
    with TestClient(app2) as client2:
        restored = client2.get(f"/api/projects/{project_id}", headers=_headers())
        assert restored.status_code == 200, restored.text
        assert restored.json()["name"] == "Stage 42 lifecycle project"
        app_db2 = app2.state.container.projects.app_db
        # A fresh process-local database instance and connection registry.
        assert app_db2 is not app_db
        assert app_db2._connection_stats()["created"] >= 1
        assert app_db2._connection_stats()["closed_flag"] == 0
        assert app_db2.get_project(project_id)["name"] == "Stage 42 lifecycle project"
    remaining_threads = _wait_threads_gone({"translation-audit-worker"}, timeout=3.0)
    assert remaining_threads == []
    _record_lifecycle_metrics(
        "fastapi_testclient",
        {
            "project_id": project_id,
            "concurrent_client_threads": 12,
            "requests_per_thread": 12 * 3,
            "total_http_requests": 12 * 12 * 3,
            "background_thread_accessed_db": True,
            "connection_stats_while_running": stats_running,
            "connection_stats_after_shutdown": final_stats,
            "fresh_connection_after_restart": True,
            "project_visible_after_restart": True,
            "remaining_worker_threads": remaining_threads,
        },
    )


def test_uvicorn_server_can_stop_release_port_and_restart(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    # Seed with the real ProjectService against the isolated temporary dir.
    projects = ProjectService(runtime)
    try:
        created = projects.create_project(
            "Stage 42 uvicorn project", source_language="en", target_language="zh-CN"
        )
        project_id = created["project_id"]
    finally:
        projects.close()

    port = _free_port()
    cycle_results: list[dict] = []
    for cycle in range(2):
        app = create_app(runtime_config=runtime, credential_store=MemoryCredentialStore())
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            lifespan="on",
        )
        server = uvicorn.Server(config)
        server_thread = threading.Thread(
            target=server.run, name=f"stage42-uvicorn-{cycle}", daemon=True
        )
        server_thread.start()
        try:
            _wait_started(server, server_thread)
            base = f"http://127.0.0.1:{port}"

            def http_worker(_: int) -> int:
                status, data = _get_json(f"{base}/api/projects", token="stage42-test-token")
                assert status == 200 and any(item["project_id"] == project_id for item in data)
                status, project = _get_json(
                    f"{base}/api/projects/{project_id}", token="stage42-test-token"
                )
                assert status == 200 and project["name"] == "Stage 42 uvicorn project"
                return 1

            with ThreadPoolExecutor(max_workers=16) as pool:
                assert sum(pool.map(http_worker, range(16 * 25))) == 400
        finally:
            server.should_exit = True
            server_thread.join(timeout=15)
        assert not server_thread.is_alive(), "uvicorn thread did not stop"
        # Port is released immediately after shutdown.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
        finally:
            probe.close()
        # Worker thread from this app instance must have stopped (no leak).
        remaining = _wait_threads_gone(
            {"translation-audit-worker", "AnyIO worker thread"}, timeout=3.0
        )
        assert remaining == [], remaining
        assert threading.active_count() < 48
        cycle_results.append(
            {
                "cycle": cycle + 1,
                "port": port,
                "concurrent_request_threads": 16,
                "http_requests": 16 * 25 * 2,
                "port_rebind_after_shutdown": True,
                "remaining_worker_threads": remaining,
                "thread_count_after_shutdown": threading.active_count(),
            }
        )

    # Data remains intact and the database file is readable after both cycles.
    verify = ProjectService(runtime)
    try:
        assert verify.get_project(project_id)["name"] == "Stage 42 uvicorn project"
    finally:
        verify.close()
    _record_lifecycle_metrics(
        "uvicorn_real_socket",
        {
            "project_id": project_id,
            "cycles": cycle_results,
            "database_readable_after_restart": True,
            "total_http_requests": sum(item["http_requests"] for item in cycle_results),
        },
    )
