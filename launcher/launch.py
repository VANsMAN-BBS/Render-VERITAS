"""Windows-first local launcher for Translation Audit.

Responsibilities:
- locate the repository and .venv without relying on the current directory;
- start FastAPI (and Vite in development mode);
- poll real HTTP readiness instead of fixed sleeps;
- open the default browser only after the page is ready;
- log diagnostics without credentials;
- detect an existing instance and avoid starting duplicates;
- terminate only the child processes created by this launcher.

This module intentionally uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_API_PORT = 8010
DEFAULT_DEV_PORT = 5173
LOG_NAME = "launcher.log"


class LauncherError(RuntimeError):
    pass


@dataclass
class LauncherOptions:
    mode: str = "dev"
    data_dir: Path | None = None
    api_port: int = DEFAULT_API_PORT
    dev_port: int = DEFAULT_DEV_PORT
    no_browser: bool = False
    exit_after_ready: bool = False
    install_if_missing: bool = True


@dataclass
class ChildProcess:
    name: str
    process: subprocess.Popen[bytes]
    stdout: Any = None
    stderr: Any = None


@dataclass
class Launcher:
    options: LauncherOptions
    children: list[ChildProcess] = field(default_factory=list)
    log_handle: Any = None
    log_path: Path | None = None
    log_target: str = "stderr"
    log_origin: str = "none"
    log_failures: list[dict[str, str]] = field(default_factory=list)
    data_dir_source: str = "default"
    data_dir_warning: str | None = None
    integrity_repair: dict[str, Any] | None = None
    started_at: str = ""
    api_url: str = ""
    page_url: str = ""

    def __post_init__(self) -> None:
        self.root = ROOT
        self.web = self.root / "apps" / "web"
        self.python = self.root / ".venv" / "Scripts" / "python.exe"
        self.data_dir, self.data_dir_source, self.data_dir_warning = self._resolve_data_dir()
        self.logs_dir = self.data_dir / "logs"
        self._setup_logging()
        self.api_url = f"http://127.0.0.1:{self.options.api_port}"
        self.page_url = (
            f"http://127.0.0.1:{self.options.dev_port}/"
            if self.options.mode == "dev"
            else f"http://127.0.0.1:{self.options.api_port}/"
        )

    # ---------------------------------------------------------------- data dir
    @staticmethod
    def _default_data_dir() -> Path:
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "TranslationAudit"
        return Path.home() / "AppData" / "Local" / "TranslationAudit"

    @staticmethod
    def _probe_writable(path: Path) -> tuple[bool, str]:
        """Return (writable, reason). Never raises for a filesystem error."""

        try:
            path.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            return False, "permission denied while creating the directory"
        except FileExistsError:
            return False, "path exists but is not a directory"
        except NotADirectoryError:
            return False, "a parent path is not a directory"
        except OSError as exc:
            return False, f"{type(exc).__name__}: {exc}"
        probe = path / f".write-probe-{os.getpid()}"
        try:
            probe.write_bytes(b"ok")
        except PermissionError:
            return False, "permission denied while writing a probe file"
        except OSError as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
        return True, ""

    def _try_repair_python_integrity(self) -> dict[str, Any] | None:
        """Repair a low-integrity venv interpreter that cannot write user data.

        A venv created by a low-integrity process can inherit a Low Mandatory
        Label. Such a process cannot write the normal Medium-integrity
        ``%LOCALAPPDATA%`` data directory even though the user owns it. The
        launcher tries a one-time, clearly logged ACL integrity repair and
        retries the probe; if it still fails, the existing error path remains.
        """

        if os.name != "nt" or not self.python.is_file():
            return None
        try:
            result = subprocess.run(
                [
                    "icacls",
                    str(self.python),
                    "/setintegritylevel",
                    "Medium",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except Exception as exc:
            return {
                "action": "set_integrity_medium",
                "status": "failed",
                "python": str(self.python),
                "error": type(exc).__name__,
            }
        if result.returncode != 0:
            return {
                "action": "set_integrity_medium",
                "status": "failed",
                "python": str(self.python),
                "error": (result.stderr or result.stdout or "").strip()[:300],
            }
        return {
            "action": "set_integrity_medium",
            "status": "ok",
            "python": str(self.python),
        }

    @staticmethod
    def _has_existing_data(path: Path) -> bool:
        try:
            if (path / "app.db").is_file():
                return True
            projects = path / "projects"
            if projects.is_dir():
                return any(projects.iterdir())
        except OSError:
            return False
        return False

    def _fallback_data_dirs(self) -> list[tuple[Path, str]]:
        candidates: list[tuple[Path, str]] = [(self.root / ".userdata", "project_fallback")]
        try:
            candidates.append((Path(tempfile.gettempdir()) / "TranslationAudit-data", "temp_fallback"))
        except OSError:
            pass
        return candidates

    def _resolve_data_dir(self) -> tuple[Path, str, str | None]:
        """Resolve the single data root used by both the DB and the logs.

        Priority:
        1. explicit ``--data-dir`` (must be writable, otherwise fail);
        2. ``TRANSLATION_AUDIT_DATA_DIR`` (must be writable, otherwise fail);
        3. ``%LOCALAPPDATA%\\TranslationAudit``; if it is not writable and holds
           no data yet, fall back to a writable project/temp directory with a
           loud warning. Existing data is never silently relocated.
        """

        if self.options.data_dir is not None:
            path = Path(self.options.data_dir).expanduser()
            writable, reason = self._probe_writable(path)
            if not writable:
                raise LauncherError(
                    f"configured data directory is not writable: {path} ({reason})"
                )
            return path, "cli", None

        env_value = os.environ.get("TRANSLATION_AUDIT_DATA_DIR", "").strip()
        if env_value:
            path = Path(env_value).expanduser()
            writable, reason = self._probe_writable(path)
            if not writable:
                raise LauncherError(
                    f"TRANSLATION_AUDIT_DATA_DIR is not writable: {path} ({reason})"
                )
            return path, "env", None

        default = self._default_data_dir()
        writable, reason = self._probe_writable(default)
        if writable:
            return default, "default", None

        # A low-integrity venv interpreter is a common cause: it cannot write
        # the normal Medium-integrity data directory even though the user owns
        # it. Repair the interpreter label once and retry before considering a
        # fallback, so existing user data is never silently abandoned.
        repair = self._try_repair_python_integrity()
        if repair is not None:
            self.integrity_repair = repair
            if repair.get("status") == "ok":
                writable, reason = self._probe_writable(default)
                if writable:
                    return (
                        default,
                        "default",
                        "launcher repaired a low-integrity Python interpreter and "
                        "kept the existing data directory",
                    )

        if self._has_existing_data(default):
            raise LauncherError(
                f"default data directory is not writable but already contains data: "
                f"{default} ({reason}); the launcher Python may run at low integrity. "
                "Set TRANSLATION_AUDIT_DATA_DIR to a writable directory or repair the "
                "interpreter integrity, then try again"
            )

        failures: list[str] = []
        for candidate, label in self._fallback_data_dirs():
            fallback_writable, fallback_reason = self._probe_writable(candidate)
            if fallback_writable:
                warning = (
                    f"default data directory {default} is not writable ({reason}); "
                    f"using {candidate} instead"
                )
                return candidate, label, warning
            failures.append(f"{candidate}: {fallback_reason}")
        detail = "; ".join(failures) if failures else "no fallback candidates"
        raise LauncherError(
            f"default data directory {default} is not writable ({reason}) and no "
            f"fallback is writable ({detail})"
        )

    # ---------------------------------------------------------------- logging
    def _log_candidates(self) -> list[tuple[Path, str]]:
        candidates: list[tuple[Path, str]] = []
        seen: set[str] = set()

        def add(path: Path, label: str) -> None:
            key = str(path).lower()
            if key not in seen:
                seen.add(key)
                candidates.append((path, label))

        add(self.data_dir / "logs" / LOG_NAME, "data_dir")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            add(Path(local) / "TranslationAudit" / "logs" / LOG_NAME, "localappdata")
        temp_base = os.environ.get("TEMP") or os.environ.get("TMP")
        if not temp_base:
            try:
                temp_base = tempfile.gettempdir()
            except OSError:
                temp_base = None
        if temp_base:
            add(Path(temp_base) / "TranslationAudit" / "logs" / LOG_NAME, "temp")
        return candidates

    @staticmethod
    def _open_log_candidate(path: Path) -> tuple[Any, str]:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            return None, "permission denied while creating the log directory"
        except FileExistsError:
            return None, "log directory path exists but is not a directory"
        except NotADirectoryError:
            return None, "a parent of the log directory is not a directory"
        except OSError as exc:
            return None, f"{type(exc).__name__}: {exc}"
        try:
            return path.open("a", encoding="utf-8"), ""
        except PermissionError:
            return None, "permission denied while opening the log file"
        except FileNotFoundError:
            return None, "log directory disappeared before the file could be opened"
        except IsADirectoryError:
            return None, "log file path is a directory"
        except NotADirectoryError:
            return None, "a parent of the log file is not a directory"
        except OSError as exc:
            return None, f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _warn(message: str) -> None:
        print(f"[launcher] {message}", file=sys.stderr)

    def _setup_logging(self) -> None:
        """Open a log file if possible; never let logging block startup."""

        failures: list[dict[str, str]] = []
        for path, label in self._log_candidates():
            handle, error = self._open_log_candidate(path)
            if handle is not None:
                self.log_handle = handle
                self.log_path = path
                self.log_target = "file"
                self.log_origin = label
                self.log_failures = failures
                if failures:
                    self._warn(f"primary log location unavailable; using {path} ({label}).")
                    for failure in failures:
                        self._warn(f"  skipped {failure['path']}: {failure['error']}")
                return
            failures.append({"path": str(path), "label": label, "error": error})
        self.log_handle = None
        self.log_path = None
        self.log_target = "stderr"
        self.log_origin = "stderr"
        self.log_failures = failures
        self._warn("no writable log file was found; logging to stderr.")
        for failure in failures:
            self._warn(f"  failed {failure['path']}: {failure['error']}")

    def log(self, event: str, **fields: Any) -> None:
        payload = {
            "ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "event": event,
            **fields,
        }
        line = json.dumps(payload, ensure_ascii=False)
        if self.log_handle is not None:
            try:
                self.log_handle.write(line + "\n")
                self.log_handle.flush()
                return
            except OSError as exc:
                self._warn(f"log write failed ({type(exc).__name__}); switching to stderr.")
                try:
                    self.log_handle.close()
                except OSError:
                    pass
                self.log_handle = None
                self.log_path = None
                self.log_target = "stderr"
                self.log_origin = "stderr"
        print(line, file=sys.stderr)

    def close_log(self) -> None:
        if self.log_handle:
            try:
                self.log_handle.close()
            except OSError:
                pass
            self.log_handle = None

    # ---------------------------------------------------------------- HTTP
    @staticmethod
    def http_get(url: str, timeout: float = 2.0) -> tuple[int, bytes, str]:
        request = urllib.request.Request(url, headers={"Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read(2_000_000), response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(100_000), exc.headers.get("Content-Type", "")
        except Exception as exc:
            raise LauncherError(f"HTTP request failed: {type(exc).__name__}") from exc

    def health(self) -> dict[str, Any] | None:
        try:
            status, body, _ = self.http_get(f"{self.api_url}/api/health", timeout=1.5)
        except LauncherError:
            return None
        if status != 200:
            return None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            return None
        if "app_db_ready" not in payload:
            return None
        return payload

    def page_ready(self, url: str) -> bool:
        try:
            status, body, content_type = self.http_get(url, timeout=2.0)
        except LauncherError:
            return False
        if status != 200 or not body:
            return False
        if "text/html" not in content_type.lower():
            return False
        return True

    def session_status(self) -> str:
        try:
            status, body, _ = self.http_get(f"{self.api_url}/api/session", timeout=1.5)
        except LauncherError:
            return "unavailable"
        if status == 200:
            try:
                payload = json.loads(body.decode("utf-8"))
                return "ok" if payload.get("token") and payload.get("csrf_token") else "malformed"
            except (ValueError, UnicodeDecodeError):
                return "malformed"
        if status == 403:
            # Origin rejection is a security behavior, not a startup failure.
            return "origin_rejected"
        return f"http_{status}"

    @staticmethod
    def port_open(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            return sock.connect_ex(("127.0.0.1", port)) == 0

    def wait_for(self, description: str, predicate: Callable[[], bool], timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                self.log("readiness", check=description, status="ready")
                return True
            time.sleep(0.25)
        self.log("readiness", check=description, status="timeout", timeout_seconds=timeout)
        return False

    # ---------------------------------------------------------------- process
    def _log_paths(self, prefix: str) -> tuple[Path, Path]:
        return (
            self.logs_dir / f"{prefix}.out.log",
            self.logs_dir / f"{prefix}.err.log",
        )

    def _open_child_log(self, path: Path) -> Any:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            return path.open("ab")
        except OSError:
            return None

    def _popen(
        self,
        name: str,
        command: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        prefix: str,
    ) -> ChildProcess:
        out_path, err_path = self._log_paths(prefix)
        stdout = self._open_child_log(out_path)
        stderr = self._open_child_log(err_path)
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            process = subprocess.Popen(
                command,
                cwd=str(cwd),
                env=env,
                stdout=stdout if stdout is not None else subprocess.DEVNULL,
                stderr=stderr if stderr is not None else subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except OSError as exc:
            for handle in (stdout, stderr):
                if handle is not None:
                    handle.close()
            raise LauncherError(f"could not start {name}: {exc}") from exc
        child = ChildProcess(name=name, process=process, stdout=stdout, stderr=stderr)
        self.children.append(child)
        self.log("child_started", name=name, pid=process.pid, cwd=str(cwd))
        return child

    def stop_children(self) -> None:
        for child in reversed(self.children):
            process = child.process
            if process.poll() is None:
                self.log("child_stopping", name=child.name, pid=process.pid)
                try:
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            capture_output=True,
                            text=True,
                            timeout=15,
                        )
                    else:
                        process.terminate()
                        process.wait(timeout=15)
                except Exception as exc:
                    self.log("child_stop_error", name=child.name, pid=process.pid, error=type(exc).__name__)
                    try:
                        process.kill()
                    except OSError:
                        pass
            for handle in (child.stdout, child.stderr):
                if handle is None:
                    continue
                try:
                    handle.close()
                except Exception:
                    pass
        self.children.clear()

    def terminate_after_ready(self) -> None:
        self.stop_children()

    # ---------------------------------------------------------------- frontend
    @staticmethod
    def _find_package_manager() -> str:
        for name in ("pnpm.cmd", "pnpm", "npm.cmd", "npm"):
            found = shutil.which(name)
            if found:
                return found
        raise LauncherError("pnpm/npm was not found on PATH; install Node.js first")

    def ensure_frontend_dependencies(self) -> None:
        if (self.web / "node_modules").is_dir():
            return
        if not self.options.install_if_missing:
            raise LauncherError("frontend node_modules is missing; run pnpm install")
        package_manager = self._find_package_manager()
        out_path, err_path = self._log_paths("frontend-install")
        self.log("frontend_install_started", package_manager=package_manager)
        with out_path.open("ab") as out, err_path.open("ab") as err:
            result = subprocess.run(
                [package_manager, "install"],
                cwd=str(self.web),
                stdout=out,
                stderr=err,
                timeout=1200,
            )
        self.log("frontend_install_finished", returncode=result.returncode)
        if result.returncode != 0:
            raise LauncherError(f"frontend dependency install failed; see {err_path.name}")

    def resolve_dist(self) -> Path:
        configured = os.environ.get("TRANSLATION_AUDIT_WEB_DIST")
        if configured:
            dist = Path(configured).expanduser().resolve()
            if not (dist / "index.html").is_file():
                raise LauncherError(
                    f"configured frontend dist is missing: {dist}; run pnpm run build"
                )
            return dist
        dist = self.web / "dist"
        if not (dist / "index.html").is_file():
            self.ensure_frontend_dependencies()
            package_manager = self._find_package_manager()
            out_path, err_path = self._log_paths("frontend-build")
            self.log("frontend_build_started", package_manager=package_manager)
            with out_path.open("ab") as out, err_path.open("ab") as err:
                result = subprocess.run(
                    [package_manager, "run", "build"],
                    cwd=str(self.web),
                    stdout=out,
                    stderr=err,
                    timeout=1200,
                )
            self.log("frontend_build_finished", returncode=result.returncode)
            if result.returncode != 0 or not (dist / "index.html").is_file():
                raise LauncherError(f"frontend build failed or dist is missing; see {err_path.name}")
        return dist

    def start_vite(self, api_port: int) -> ChildProcess:
        self.ensure_frontend_dependencies()
        package_manager = self._find_package_manager()
        env = self._child_env(api_port, dist=None, dev=True)
        return self._popen(
            "vite",
            [package_manager, "dev", "--host", "127.0.0.1", "--port", str(self.options.dev_port)],
            cwd=self.web,
            env=env,
            prefix="dev-web",
        )

    # ---------------------------------------------------------------- API
    def _child_env(self, api_port: int, *, dist: Path | None, dev: bool) -> dict[str, str]:
        env = dict(os.environ)
        env["TRANSLATION_AUDIT_DATA_DIR"] = str(self.data_dir)
        env["TRANSLATION_AUDIT_API_HOST"] = "127.0.0.1"
        env["TRANSLATION_AUDIT_API_PORT"] = str(api_port)
        env["TRANSLATION_AUDIT_LOG_LEVEL"] = "INFO"
        env["VITE_API_PORT"] = str(api_port)
        stage8 = self.root / "workspace" / "real_epub_test" / "stage8" / "data"
        if stage8.is_dir():
            env["TRANSLATION_AUDIT_STAGE8_DATA_DIR"] = str(stage8)
        if dist is not None:
            env["TRANSLATION_AUDIT_WEB_DIST"] = str(dist)
        else:
            env.pop("TRANSLATION_AUDIT_WEB_DIST", None)
        return env

    def start_api(self, *, dist: Path | None) -> ChildProcess:
        if not self.python.is_file():
            raise LauncherError(f"Python environment not found: {self.python}")
        env = self._child_env(self.options.api_port, dist=dist, dev=dist is None)
        return self._popen(
            "api",
            [str(self.python), "-m", "translation_audit.api.main"],
            cwd=self.root,
            env=env,
            prefix="prod-api" if dist is not None else "dev-api",
        )

    # ---------------------------------------------------------------- browser
    def open_browser(self, url: str) -> bool:
        if self.options.no_browser:
            self.log("browser_open", status="skipped", url=url)
            return True
        if os.name == "nt":
            try:
                os.startfile(url)  # type: ignore[attr-defined]
                self.log("browser_open", status="started", method="os.startfile", url=url)
                return True
            except Exception as exc:
                self.log("browser_open", status="fallback", method="os.startfile", error=type(exc).__name__, url=url)
            try:
                subprocess.Popen(["cmd.exe", "/c", "start", "", url], close_fds=True)
                self.log("browser_open", status="started", method="cmd start", url=url)
                return True
            except Exception as exc:
                self.log("browser_open", status="failed", method="cmd start", error=type(exc).__name__, url=url)
        try:
            opened = webbrowser.open(url, new=2)
            self.log("browser_open", status="started" if opened else "failed", method="webbrowser", url=url)
            return bool(opened)
        except Exception as exc:
            self.log("browser_open", status="failed", method="webbrowser", error=type(exc).__name__, url=url)
            return False

    # ---------------------------------------------------------------- run
    def existing_instance(self) -> bool | None:
        """Detect an existing instance.

        Returns:
        - True: a complete instance is already running (browser opened);
        - False: no Translation Audit API is running;
        - None: the API is healthy but the development page is absent, so the
          caller may start only Vite against the existing API.
        """

        health = self.health()
        if health is None:
            if self.port_open(self.options.api_port):
                raise LauncherError(
                    f"port {self.options.api_port} is occupied by a non-Translation-Audit service"
                )
            return False
        self.log("existing_instance", status="found", version=health.get("version"))
        if self.options.mode == "production":
            if not self.page_ready(self.page_url):
                raise LauncherError(
                    "an existing API instance is running but its production page is not available"
                )
            self.open_browser(self.page_url)
            return True
        if self.page_ready(self.page_url):
            self.open_browser(self.page_url)
            return True
        if self.port_open(self.options.dev_port):
            raise LauncherError(
                f"port {self.options.dev_port} is occupied but is not the Translation Audit Vite page"
            )
        # The API is healthy and the dev port is free: reuse the API and start
        # only the Vite frontend. This is the normal case after a user closes
        # the shell that previously hosted Vite.
        return None

    def run(self) -> int:
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.log(
            "launcher_start",
            mode=self.options.mode,
            root=str(self.root),
            python=str(self.python),
            data_dir=str(self.data_dir),
            data_dir_source=self.data_dir_source,
            data_dir_warning=self.data_dir_warning,
            log_target=self.log_target,
            log_path=str(self.log_path) if self.log_path is not None else None,
            api_port=self.options.api_port,
            dev_port=self.options.dev_port,
            page_url=self.page_url,
        )
        if self.integrity_repair:
            self.log("integrity_repair", **self.integrity_repair)
        print(f"Data directory: {self.data_dir} ({self.data_dir_source})")
        print(f"Log target: {self.log_path if self.log_path is not None else 'stderr'}")
        if self.data_dir_warning:
            print(f"[launcher] Warning: {self.data_dir_warning}", file=sys.stderr)
        api_child: ChildProcess | None = None
        vite_child: ChildProcess | None = None
        try:
            existing = self.existing_instance()
            if existing is True:
                self.log("launcher_exit", status="existing_instance", code=0)
                print(f"Translation Audit is already running: {self.page_url}")
                return 0

            if existing is None:
                # The API is already healthy; only the development frontend is
                # missing. Reuse the API and start Vite as the only child.
                self.log("frontend_only_start", api_url=self.api_url)
                vite_child = self.start_vite(self.options.api_port)

                def existing_vite_ready() -> bool:
                    if vite_child.process.poll() is not None:
                        raise LauncherError(
                            f"Vite exited during startup with code {vite_child.process.returncode}"
                        )
                    return self.page_ready(self.page_url)

                if not self.wait_for("vite page", existing_vite_ready, 60):
                    raise LauncherError("Vite page did not become reachable")
            elif self.options.mode == "production":
                dist = self.resolve_dist()
                self.log("frontend_dist", path=str(dist))
                api_child = self.start_api(dist=dist)
            else:
                api_child = self.start_api(dist=None)

                def api_ready() -> bool:
                    if api_child.process.poll() is not None:
                        raise LauncherError(
                            f"FastAPI exited during startup with code {api_child.process.returncode}"
                        )
                    return self.health() is not None

                if not self.wait_for("api health", api_ready, 60):
                    raise LauncherError("FastAPI did not become healthy")
                vite_child = self.start_vite(self.options.api_port)

                def vite_ready() -> bool:
                    if vite_child.process.poll() is not None:
                        raise LauncherError(
                            f"Vite exited during startup with code {vite_child.process.returncode}"
                        )
                    return self.page_ready(self.page_url)

                if not self.wait_for("vite page", vite_ready, 60):
                    raise LauncherError("Vite page did not become reachable")

            def api_ready_final() -> bool:
                if api_child is not None and api_child.process.poll() is not None:
                    raise LauncherError(
                        f"FastAPI exited during startup with code {api_child.process.returncode}"
                    )
                return self.health() is not None

            if not self.wait_for("api health", api_ready_final, 60):
                raise LauncherError("FastAPI did not become healthy")
            if not self.wait_for("frontend page", lambda: self.page_ready(self.page_url), 60):
                raise LauncherError("frontend page did not become reachable")
            session = self.session_status()
            self.log("session_bootstrap", status=session)
            if session == "origin_rejected":
                self.log("session_bootstrap_note", message="origin rejected; browser same-origin bootstrap is still required")
            if not self.open_browser(self.page_url):
                print(f"Browser could not be opened automatically. Open this URL manually: {self.page_url}")
                self.log("browser_manual_required", url=self.page_url)

            print("")
            print(f"Translation Audit is running ({self.options.mode}).")
            print(f"Open: {self.page_url}")
            print("Press Ctrl+C to stop only the processes started by this launcher.")
            print(f"Logs: {self.log_path if self.log_path is not None else 'stderr'}")
            print("")
            if self.options.exit_after_ready:
                self.log("launcher_exit", status="exit_after_ready", code=0)
                return 0
            while True:
                for child in self.children:
                    if child.process.poll() is not None:
                        self.log(
                            "child_exited",
                            name=child.name,
                            pid=child.process.pid,
                            code=child.process.returncode,
                        )
                        raise LauncherError(f"{child.name} exited unexpectedly")
                time.sleep(1)
        except KeyboardInterrupt:
            self.log("launcher_exit", status="interrupted", code=0)
            return 0
        except Exception as exc:
            self.log("launcher_error", error=type(exc).__name__, message=str(exc))
            print(f"Startup failed: {exc}", file=sys.stderr)
            print(f"Logs: {self.log_path if self.log_path is not None else 'stderr'}", file=sys.stderr)
            print(f"URL (after fixing the error): {self.page_url}", file=sys.stderr)
            return 1
        finally:
            self.stop_children()
            self.log("launcher_finished", finished_at=datetime.now(timezone.utc).isoformat())
            self.close_log()


def _parse_args(argv: list[str] | None = None) -> LauncherOptions:
    parser = argparse.ArgumentParser(description="Translation Audit Windows launcher")
    parser.add_argument("--mode", choices=["dev", "production"], default="dev")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--api-port", type=int, default=int(os.environ.get("TRANSLATION_AUDIT_API_PORT", DEFAULT_API_PORT)))
    parser.add_argument("--dev-port", type=int, default=DEFAULT_DEV_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--exit-after-ready", action="store_true")
    parser.add_argument("--no-install", action="store_true")
    args = parser.parse_args(argv)
    return LauncherOptions(
        mode=args.mode,
        data_dir=args.data_dir,
        api_port=args.api_port,
        dev_port=args.dev_port,
        no_browser=args.no_browser,
        exit_after_ready=args.exit_after_ready,
        install_if_missing=not args.no_install,
    )


def main(argv: list[str] | None = None) -> int:
    options = _parse_args(argv)
    try:
        launcher = Launcher(options)
    except LauncherError as exc:
        print(f"Startup failed: {exc}", file=sys.stderr)
        print(
            "Set TRANSLATION_AUDIT_DATA_DIR to a writable directory and try again.",
            file=sys.stderr,
        )
        return 1
    return launcher.run()


if __name__ == "__main__":
    raise SystemExit(main())
