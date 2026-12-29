# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Backend de loopback empaquetado para el lanzador nativo de macOS."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO, TextIO, cast

from yoltech.core.errors import UnsupportedFormatError
from yoltech.core.pdf_backends.config import PdfBackendSettings

_DEFAULT_LOG_MAX_BYTES = 1_000_000
_UPLOAD_DIR_PATTERN = re.compile(r"^yoltech-webapp-(?P<pid>\d+)-")
_TRACEBACK_FRAME_PATTERN = re.compile(
    r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<function>[^\s]+)\s*$'
)
_SAFE_TRACEBACK_MARKERS = frozenset(
    {
        "Traceback (most recent call last):",
        "During handling of the above exception, another exception occurred:",
        "The above exception was the direct cause of the following exception:",
    }
)


class SanitizedRotatingLog:
    """Destino de stderr seguro para PII, con un único respaldo rotado y acotado."""

    encoding = "utf-8"

    def __init__(self, path: Path, *, max_bytes: int = _DEFAULT_LOG_MAX_BYTES) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self.path = path
        self.backup_path = path.with_name(f"{path.name}.1")
        self.max_bytes = max_bytes
        self._buffer = ""
        self._lock = threading.RLock()
        self._closed = False
        self._handle: BinaryIO
        self._size = 0
        self._prepare_directory()
        # Purga los logs creados por versiones anteriores de la app, sin sanitizar.
        self.path.unlink(missing_ok=True)
        self.backup_path.unlink(missing_ok=True)
        self._open_new_file()

    def _prepare_directory(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.path.parent.chmod(0o700)
        except OSError:
            pass

    def _open_new_file(self) -> None:
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self._handle = os.fdopen(fd, "wb", buffering=0)
        self._size = 0

    def write(self, value: str) -> int:
        if not isinstance(value, str):
            value = str(value)
        with self._lock:
            if self._closed:
                raise ValueError("I/O operation on closed log")
            self._buffer += value
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                self._emit(_sanitize_stderr_line(line))
        return len(value)

    def _emit(self, line: str) -> None:
        payload = f"{line}\n".encode("utf-8", errors="replace")
        if len(payload) > self.max_bytes:
            digest = hashlib.sha256(payload).hexdigest()
            payload = f"stderr_line_sha256={digest}\n".encode("ascii")
        if self._size and self._size + len(payload) > self.max_bytes:
            self._rotate()
        self._handle.write(payload)
        self._size += len(payload)

    def _rotate(self) -> None:
        self._handle.close()
        self.backup_path.unlink(missing_ok=True)
        self.path.replace(self.backup_path)
        self._open_new_file()

    def flush(self) -> None:
        with self._lock:
            if not self._closed:
                self._handle.flush()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._buffer:
                self._emit(_sanitize_stderr_line(self._buffer))
                self._buffer = ""
            self._handle.close()
            self._closed = True

    def isatty(self) -> bool:
        return False


def _sanitize_stderr_line(line: str) -> str:
    stripped = line.strip()
    if stripped in _SAFE_TRACEBACK_MARKERS:
        return stripped

    frame = _TRACEBACK_FRAME_PATTERN.match(line)
    if frame is not None:
        path = frame.group("path").replace("\\", "/")
        marker = "/yoltech/"
        if marker in path:
            path = f"yoltech/{path.split(marker, 1)[1]}"
        elif not path.startswith("yoltech/"):
            path = Path(path).name
        function = re.sub(r"[^A-Za-z0-9_<>.]", "_", frame.group("function"))
        return f'  File "{path}", line {frame.group("line")}, in {function}'

    exception = re.match(r"^(?P<type>[A-Za-z_][A-Za-z0-9_.]*)(?::\s*(?P<message>.*))?$", stripped)
    if exception is not None and exception.group("type").endswith(
        ("Error", "Exception", "Warning", "Interrupt", "Exit")
    ):
        message = exception.group("message") or ""
        digest = hashlib.sha256(message.encode("utf-8", errors="replace")).hexdigest()
        return f"{exception.group('type')}: message_sha256={digest}"

    digest = hashlib.sha256(line.encode("utf-8", errors="replace")).hexdigest()
    return f"stderr_line_sha256={digest}"


@contextmanager
def _mac_stderr_log(path: Path | None) -> Iterator[None]:
    if path is None:
        yield
        return
    original = sys.stderr
    log = SanitizedRotatingLog(path)
    sys.stderr = cast(TextIO, log)
    try:
        yield
    finally:
        sys.stderr = original
        log.close()


def _pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_orphaned_upload_dirs(
    temp_root: Path | None = None,
    *,
    current_pid: int | None = None,
    legacy_max_age_seconds: float = 24 * 60 * 60,
) -> list[Path]:
    """Elimina las cargas con PID muerto y los directorios antiguos sin PID."""

    root = Path(tempfile.gettempdir()) if temp_root is None else temp_root
    this_pid = os.getpid() if current_pid is None else current_pid
    now = time.time()
    removed: list[Path] = []
    for candidate in root.glob("yoltech-webapp-*"):
        if not candidate.is_dir():
            continue
        match = _UPLOAD_DIR_PATTERN.match(candidate.name)
        if match is not None:
            owner_pid = int(match.group("pid"))
            should_remove = owner_pid != this_pid and not _pid_is_running(owner_pid)
        else:
            try:
                should_remove = now - candidate.stat().st_mtime >= legacy_max_age_seconds
            except OSError:
                continue
        if should_remove:
            shutil.rmtree(candidate, ignore_errors=True)
            if not candidate.exists():
                removed.append(candidate)
    return removed


def start_parent_stdin_watch(server: Any, stream: BinaryIO) -> threading.Thread:
    """Solicita un apagado ordenado en cuanto se cierra el pipe del lanzador nativo."""

    def watch() -> None:
        try:
            while stream.read(4096):
                pass
        except (OSError, ValueError):
            pass
        server.should_exit = True

    thread = threading.Thread(target=watch, name="mac-parent-watch", daemon=True)
    thread.start()
    return thread


def apply_runtime_config(
    config_path: Path,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> PdfBackendSettings:
    """Selecciona la distribución de Mac con cierre seguro (fail-closed) desde un archivo de configuración empaquetado."""

    target = os.environ if environ is None else environ
    resolved = config_path.expanduser().resolve()
    target["YOLTECH_DISTRIBUTION_CONFIG"] = str(resolved)
    settings = PdfBackendSettings.from_env(target)
    if settings.distribution != "mac-app-lab":
        raise UnsupportedFormatError(
            f"Mac app requires distribution 'mac-app-lab', got {settings.distribution!r}"
        )
    return settings


def reserve_loopback_socket() -> tuple[socket.socket, int]:
    """Enlaza un puerto de loopback efímero y lo reserva para uvicorn."""

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2048)
    except Exception:
        listener.close()
        raise
    return listener, int(listener.getsockname()[1])


def startup_payload(*, port: int, token: str) -> dict[str, str]:
    """Devuelve el único mensaje JSON que consume el lanzador en Swift."""

    return {
        "event": "ready",
        "url": f"http://127.0.0.1:{port}/?t={token}",
    }


def default_ui_language(saved_language: str | None, system_language: str | None) -> str:
    if saved_language in {"es"}:
        return saved_language
    return "es"


def serve(config_path: Path) -> int:
    """Ejecuta una sesión web de la app nativa hasta que el lanzador la termine."""

    apply_runtime_config(config_path)
    os.environ["YOLTECH_MAC_APP"] = "1"

    from yoltech.mac_app.bundled_models import MacModelManager

    import uvicorn

    from yoltech.webapp.app import create_app
    from yoltech.webapp.user_settings import (
        load_mask_amounts,
        load_strict_mode,
        load_ui_language,
    )

    system_language = os.environ.get("YOLTECH_SYSTEM_UI_LANGUAGE")
    default_language = default_ui_language(load_ui_language(), system_language)

    sweep_orphaned_upload_dirs()
    app = create_app(
        strict_mode=load_strict_mode(),
        mask_amounts=load_mask_amounts(),
        check_updates=False,
        upload_dir_prefix=f"yoltech-webapp-{os.getpid()}-",
        default_language=default_language,
    )
    listener, port = reserve_loopback_socket()
    app.state.port = port
    app.state.mac_app = True
    app.state.require_language_models = True
    app.state.model_onboarding_dismissed = False
    app.state.mac_model_manager = MacModelManager(model_root)
    app.state.mac_updates_configured = os.environ.get("YOLTECH_MAC_UPDATES_CONFIGURED") == "1"
    app.state.mac_auto_update_check = os.environ.get("YOLTECH_MAC_AUTO_UPDATE_CHECK") == "1"
    state = app.state.session_manager.current()
    print(json.dumps(startup_payload(port=port, token=state.token)), flush=True)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    parent_stdin = cast(BinaryIO, getattr(sys.stdin, "buffer", sys.stdin))
    start_parent_stdin_watch(server, parent_stdin)
    try:
        server.run(sockets=[listener])
    finally:
        listener.close()
        app.state.session_manager.cleanup()
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--smoke-check",
        action="store_true",
        help="run an end-to-end packaged-runtime check and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.smoke_check:
        try:
            from yoltech.mac_app.smoke import run_smoke_check

            report: dict[str, Any] = run_smoke_check(args.config)
        except Exception as exc:
            report = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(report, sort_keys=True))
        return 0 if report.get("passed") is True else 1
    log_value = os.environ.get("YOLTECH_MAC_LOG_PATH")
    log_path = Path(log_value).expanduser() if log_value else None
    with _mac_stderr_log(log_path):
        try:
            return serve(args.config)
        except Exception:
            traceback.print_exc()
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
