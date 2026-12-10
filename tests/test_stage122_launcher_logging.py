"""Stage 12.2 launcher logging resilience and data-directory resolution tests.

These tests combine real Windows filesystem behaviour (read-only files,
directories in place of files, missing directories) with monkeypatched
environment/paths where a second writable location is required.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from launcher.launch import ChildProcess, Launcher, LauncherError, LauncherOptions


def _make(tmp_path: Path, **kwargs) -> Launcher:
    values = {"no_browser": True}
    values.update(kwargs)
    return Launcher(LauncherOptions(data_dir=tmp_path / "data", **values))


def _events(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class _FakeProcess:
    def __init__(self) -> None:
        self.pid = 4242
        self.returncode = None

    def poll(self):
        return None


# --------------------------------------------------------------------- logging
def test_normal_log_write(tmp_path: Path) -> None:
    launcher = _make(tmp_path)
    try:
        launcher.log("probe", value=1)
        assert launcher.log_target == "file"
        assert launcher.log_path == tmp_path / "data" / "logs" / "launcher.log"
        assert any(event["event"] == "probe" for event in _events(launcher.log_path))
    finally:
        launcher.close_log()


def test_primary_log_directory_missing_is_created(tmp_path: Path) -> None:
    data = tmp_path / "fresh"
    launcher = Launcher(LauncherOptions(data_dir=data, no_browser=True))
    try:
        assert (data / "logs").is_dir()
        assert launcher.log_target == "file"
        assert launcher.log_path == data / "logs" / "launcher.log"
    finally:
        launcher.close_log()


def test_log_file_path_is_directory_falls_back(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "data"
    logs = data / "logs"
    logs.mkdir(parents=True)
    (logs / "launcher.log").mkdir()
    backup = tmp_path / "backup"
    monkeypatch.setenv("LOCALAPPDATA", str(backup))
    launcher = Launcher(LauncherOptions(data_dir=data, no_browser=True))
    try:
        assert launcher.log_target == "file"
        assert launcher.log_origin == "localappdata"
        assert (backup / "TranslationAudit" / "logs" / "launcher.log").is_file()
        assert launcher.log_failures
    finally:
        launcher.close_log()


def test_readonly_log_file_falls_back(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "data"
    logs = data / "logs"
    logs.mkdir(parents=True)
    log_file = logs / "launcher.log"
    log_file.write_text("existing\n", encoding="utf-8")
    os.chmod(log_file, stat.S_IREAD)
    backup = tmp_path / "backup"
    monkeypatch.setenv("LOCALAPPDATA", str(backup))
    try:
        launcher = Launcher(LauncherOptions(data_dir=data, no_browser=True))
        try:
            assert launcher.log_target == "file"
            assert launcher.log_origin == "localappdata"
            assert launcher.log_failures
        finally:
            launcher.close_log()
    finally:
        os.chmod(log_file, stat.S_IWRITE)


def test_log_directory_path_is_file_falls_back(tmp_path: Path, monkeypatch) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "logs").write_text("not a directory", encoding="utf-8")
    backup = tmp_path / "backup"
    monkeypatch.setenv("LOCALAPPDATA", str(backup))
    launcher = Launcher(LauncherOptions(data_dir=data, no_browser=True))
    try:
        assert launcher.log_target == "file"
        assert launcher.log_origin == "localappdata"
        assert launcher.log_failures
    finally:
        launcher.close_log()


def test_all_log_locations_fail_degrades_to_stderr(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        Launcher,
        "_open_log_candidate",
        staticmethod(lambda _path: (None, "blocked for test")),
    )
    launcher = Launcher(LauncherOptions(data_dir=tmp_path / "data", no_browser=True))
    try:
        assert launcher.log_target == "stderr"
        assert launcher.log_handle is None
        assert launcher.log_failures
        capsys.readouterr()
        launcher.log("probe", value=2)
        captured = capsys.readouterr()
        assert "probe" in captured.err
    finally:
        launcher.close_log()


def test_log_degradation_does_not_block_startup(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        Launcher,
        "_open_log_candidate",
        staticmethod(lambda _path: (None, "blocked for test")),
    )
    launcher = Launcher(
        LauncherOptions(
            data_dir=tmp_path / "data",
            no_browser=True,
            mode="production",
            exit_after_ready=True,
        )
    )
    assert launcher.log_target == "stderr"
    fake = _FakeProcess()
    monkeypatch.setattr(launcher, "existing_instance", lambda: False)
    monkeypatch.setattr(launcher, "resolve_dist", lambda: tmp_path)
    monkeypatch.setattr(launcher, "start_api", lambda dist: ChildProcess("api", fake))
    monkeypatch.setattr(launcher, "wait_for", lambda *args, **kwargs: True)
    monkeypatch.setattr(launcher, "health", lambda: {"status": "ok"})
    monkeypatch.setattr(launcher, "page_ready", lambda url: True)
    monkeypatch.setattr(launcher, "session_status", lambda: "ok")
    monkeypatch.setattr(launcher, "open_browser", lambda url: True)
    monkeypatch.setattr(launcher, "stop_children", lambda: None)
    assert launcher.run() == 0


def test_child_log_open_failure_returns_none(tmp_path: Path) -> None:
    launcher = _make(tmp_path)
    try:
        launcher.logs_dir.mkdir(parents=True, exist_ok=True)
        blocked = launcher.logs_dir / "dev-api.out.log"
        blocked.mkdir()
        assert launcher._open_child_log(blocked) is None
    finally:
        launcher.close_log()


# ------------------------------------------------------------- data directory
def test_env_data_dir_takes_effect(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "stage11"
    monkeypatch.setenv("TRANSLATION_AUDIT_DATA_DIR", str(target))
    launcher = Launcher(LauncherOptions(no_browser=True))
    try:
        assert launcher.data_dir == target
        assert launcher.data_dir_source == "env"
        assert launcher.log_path == target / "logs" / "launcher.log"
    finally:
        launcher.close_log()


def test_cli_data_dir_overrides_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRANSLATION_AUDIT_DATA_DIR", str(tmp_path / "env"))
    cli_dir = tmp_path / "cli"
    launcher = Launcher(LauncherOptions(data_dir=cli_dir, no_browser=True))
    try:
        assert launcher.data_dir == cli_dir
        assert launcher.data_dir_source == "cli"
    finally:
        launcher.close_log()


def test_default_data_dir_used_when_writable(tmp_path: Path, monkeypatch) -> None:
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("TRANSLATION_AUDIT_DATA_DIR", raising=False)
    launcher = Launcher(LauncherOptions(no_browser=True))
    try:
        assert launcher.data_dir == local / "TranslationAudit"
        assert launcher.data_dir_source == "default"
        assert launcher.data_dir_warning is None
    finally:
        launcher.close_log()


def test_unwritable_default_data_dir_falls_back(tmp_path: Path, monkeypatch) -> None:
    local = tmp_path / "local"
    local.mkdir()
    (local / "TranslationAudit").write_text("blocked", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("TRANSLATION_AUDIT_DATA_DIR", raising=False)
    fallback = tmp_path / "fallback-userdata"
    monkeypatch.setattr(
        Launcher,
        "_fallback_data_dirs",
        lambda self: [(fallback, "project_fallback")],
    )
    launcher = Launcher(LauncherOptions(no_browser=True))
    try:
        assert launcher.data_dir == fallback
        assert launcher.data_dir_source == "project_fallback"
        assert launcher.data_dir_warning
        assert launcher.log_path == fallback / "logs" / "launcher.log"
    finally:
        launcher.close_log()


def test_unwritable_default_with_existing_data_is_not_relocated(
    tmp_path: Path, monkeypatch
) -> None:
    local = tmp_path / "local"
    local.mkdir()
    default = local / "TranslationAudit"
    default.mkdir()
    (default / "app.db").write_text("db", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("TRANSLATION_AUDIT_DATA_DIR", raising=False)
    monkeypatch.setattr(
        Launcher, "_probe_writable", staticmethod(lambda _path: (False, "simulated"))
    )
    with pytest.raises(LauncherError, match="already contains data"):
        Launcher(LauncherOptions(no_browser=True))


def test_explicit_unwritable_data_dir_fails_clearly(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(LauncherError, match="configured data directory is not writable"):
        Launcher(LauncherOptions(data_dir=blocker, no_browser=True))
