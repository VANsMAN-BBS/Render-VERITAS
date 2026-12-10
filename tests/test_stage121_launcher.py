"""Stage 12.1 launcher unit/integration-helper tests.

These tests use local HTTP/socket fakes for deterministic failure modes. Real
Windows BAT runs are recorded separately in stage121/validation.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from launcher.launch import ChildProcess, Launcher, LauncherError, LauncherOptions


def _launcher(tmp_path: Path, **kwargs) -> Launcher:
    values = {"no_browser": True}
    values.update(kwargs)
    options = LauncherOptions(data_dir=tmp_path / "data", **values)
    return Launcher(options)


class _ForeignHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"not translation audit")

    def log_message(self, *_args):
        return


class _HealthHandler(BaseHTTPRequestHandler):
    session_status = 200

    def do_GET(self):  # noqa: N802
        if self.path == "/api/health":
            body = json.dumps(
                {
                    "status": "ok",
                    "version": "0.2.0",
                    "data_dir_writable": True,
                    "app_db_ready": True,
                    "report_dataset_configured": True,
                    "project_count": 0,
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/session":
            if self.session_status == 403:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"LOCAL_SECURITY_REJECTED"}}')
                return
            body = json.dumps({"token": "t", "csrf_token": "c"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<html><body>Translation Audit</body></html>")

    def log_message(self, *_args):
        return


def _serve(handler) -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_wait_for_reports_timeout_without_fixed_sleep(tmp_path: Path) -> None:
    launcher = _launcher(tmp_path)
    try:
        assert launcher.wait_for("never", lambda: False, 0.3) is False
    finally:
        launcher.close_log()


def test_port_conflict_is_reported_without_killing_owner(tmp_path: Path) -> None:
    foreign, _thread = _serve(_ForeignHandler)
    port = foreign.server_address[1]
    launcher = _launcher(tmp_path, mode="production", api_port=port)
    try:
        with pytest.raises(LauncherError):
            launcher.existing_instance()
        assert foreign.fileno() >= 0
    finally:
        launcher.close_log()
        foreign.shutdown()
        foreign.server_close()


def test_low_integrity_python_is_repaired_without_switching_data_dir(
    tmp_path: Path, monkeypatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "app.db").write_bytes(b"existing")
    probes = {"count": 0}

    def fake_probe(_path: Path):
        probes["count"] += 1
        if probes["count"] == 1:
            return False, "permission denied while writing a probe file"
        return True, ""

    monkeypatch.setattr(Launcher, "_default_data_dir", staticmethod(lambda: data_dir))
    monkeypatch.setattr(Launcher, "_probe_writable", staticmethod(fake_probe))
    monkeypatch.setattr(
        Launcher,
        "_try_repair_python_integrity",
        lambda _self: {"action": "set_integrity_medium", "status": "ok"},
    )
    launcher = Launcher(LauncherOptions(mode="dev", no_browser=True))
    try:
        assert launcher.data_dir == data_dir
        assert launcher.data_dir_source == "default"
        assert launcher.integrity_repair is not None
        assert launcher.integrity_repair["status"] == "ok"
        assert "repaired" in (launcher.data_dir_warning or "")
    finally:
        launcher.close_log()


def test_existing_api_without_vite_allows_frontend_only_start(tmp_path: Path) -> None:
    server, _thread = _serve(_HealthHandler)
    port = server.server_address[1]
    launcher = _launcher(tmp_path, mode="dev", api_port=port, dev_port=59999)
    try:
        # API is healthy, dev page is absent, dev port is free: the launcher
        # should reuse the API and start only Vite.
        assert launcher.existing_instance() is None
        assert launcher.children == []
    finally:
        launcher.close_log()
        server.shutdown()
        server.server_close()


def test_existing_instance_is_reused(tmp_path: Path) -> None:
    server, _thread = _serve(_HealthHandler)
    port = server.server_address[1]
    launcher = _launcher(tmp_path, mode="production", api_port=port)
    try:
        assert launcher.existing_instance() is True
        assert launcher.children == []
    finally:
        launcher.close_log()
        server.shutdown()
        server.server_close()


def test_origin_rejected_session_is_not_treated_as_down(tmp_path: Path) -> None:
    class Handler(_HealthHandler):
        session_status = 403

    server, _thread = _serve(Handler)
    port = server.server_address[1]
    launcher = _launcher(tmp_path, mode="production", api_port=port)
    try:
        assert launcher.health() is not None
        assert launcher.session_status() == "origin_rejected"
    finally:
        launcher.close_log()
        server.shutdown()
        server.server_close()


def test_configured_missing_dist_fails_clearly(tmp_path: Path, monkeypatch) -> None:
    launcher = _launcher(tmp_path, mode="production")
    monkeypatch.setenv("TRANSLATION_AUDIT_WEB_DIST", str(tmp_path / "missing-dist"))
    try:
        with pytest.raises(LauncherError, match="dist is missing"):
            launcher.resolve_dist()
    finally:
        launcher.close_log()


def test_browser_failure_returns_false_without_raising(tmp_path: Path, monkeypatch) -> None:
    launcher = _launcher(tmp_path, mode="production", no_browser=False)
    monkeypatch.setattr("launcher.launch.os.startfile", lambda _url: (_ for _ in ()).throw(OSError("no browser")))
    monkeypatch.setattr("launcher.launch.subprocess.Popen", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("no start")))
    monkeypatch.setattr("launcher.launch.webbrowser.open", lambda *_args, **_kwargs: False)
    try:
        assert launcher.open_browser("http://127.0.0.1:8010/") is False
    finally:
        launcher.close_log()


def test_missing_python_is_reported_before_spawn(tmp_path: Path) -> None:
    launcher = _launcher(tmp_path, mode="production")
    launcher.python = tmp_path / "missing-python.exe"
    try:
        with pytest.raises(LauncherError, match="Python environment not found"):
            launcher.start_api(dist=tmp_path)
    finally:
        launcher.close_log()


def test_vite_spawn_failure_is_a_launcher_error(tmp_path: Path, monkeypatch) -> None:
    launcher = _launcher(tmp_path, mode="dev")
    monkeypatch.setattr(launcher, "ensure_frontend_dependencies", lambda: None)
    monkeypatch.setattr(launcher, "_find_package_manager", lambda: str(tmp_path / "missing-pnpm.cmd"))
    try:
        with pytest.raises(LauncherError, match="could not start vite"):
            launcher.start_vite(8010)
    finally:
        launcher.close_log()


def test_delayed_readiness_is_polled(tmp_path: Path) -> None:
    launcher = _launcher(tmp_path)
    state = {"count": 0}

    def delayed() -> bool:
        state["count"] += 1
        return state["count"] >= 3

    try:
        assert launcher.wait_for("delayed", delayed, 2.0) is True
        assert state["count"] >= 3
    finally:
        launcher.close_log()


def test_stop_children_only_terminates_owned_processes(tmp_path: Path) -> None:
    launcher = _launcher(tmp_path)
    owned = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        launcher.children.append(ChildProcess(name="owned", process=owned))
        launcher.stop_children()
        owned.wait(timeout=10)
        assert owned.poll() is not None
        assert unrelated.poll() is None
    finally:
        if unrelated.poll() is None:
            unrelated.terminate()
            unrelated.wait(timeout=10)
        launcher.close_log()
