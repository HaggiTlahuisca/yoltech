# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Punto de entrada de la CLI ``yolt``."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import yoltech
from yoltech.core.errors import YoltechError
from yoltech.core.models import PdfReduceConfig, Session, YoltechConfig
from yoltech.core.pdf_reduce.presets import config_for_profile, config_from_cli, format_bytes_es
from yoltech.core.pipeline import process_document
from yoltech.core.writers.output_paths import default_output_path

_PID_FILE = Path.home() / ".yoltech" / "run.pid"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yolt",
        description="Anonimizador de documentos sin conexión.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=(
            f"%(prog)s {yoltech.__version__}\n"
            "Licencia: AGPL-3.0-only con términos adicionales (ADDITIONAL_TERMS.md)\n"
            f"Código fuente: https://github.com/HaggiTlahuisca/yoltech/tree/v{yoltech.__version__}"
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="activa el modo estricto (las advertencias de riesgo bloquean la descarga)",
    )
    parser.add_argument(
        "--mask-amounts",
        action="store_true",
        help="enmascara los montos monetarios con símbolo de moneda (desactivado por defecto)",
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="desactiva la consulta de actualizaciones de la webapp al iniciar",
    )
    parser.add_argument(
        "--reduce-pdf",
        nargs="?",
        const="print",
        default=None,
        metavar="PERFIL",
        help="reduce el tamaño del PDF testado (perfiles: print o screen; por defecto print)",
    )
    parser.add_argument(
        "--reduce-ppi",
        type=float,
        default=None,
        metavar="PPI",
        help="resolución objetivo en PPI (9-1600) para reducir imágenes en PDF",
    )
    parser.add_argument(
        "--reduce-quality",
        type=int,
        default=None,
        metavar="CALIDAD",
        help="calidad JPEG (1-100) para imágenes en color y grises al reducir PDF",
    )
    parser.add_argument(
        "file",
        type=Path,
        nargs="?",
        help="Archivo de entrada .docx, .xlsx, .pdf, .txt, .md, .csv, .html, .htm o .rtf",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Ruta de salida (por defecto: <archivo>_yoltech_testado.<ext>)",
    )
    return parser


def _default_output(input_path: Path) -> Path:
    return default_output_path(input_path)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "serve":
        return _serve_cmd(argv[1:])
    if argv and argv[0] == "stop":
        return _stop()
    if argv and argv[0] == "doctor":
        from yoltech.cli.doctor_cmd import run as doctor_run

        return doctor_run(argv[1:])

    parser = _build_parser()
    args = parser.parse_args(argv)

    # Si se invocó `yolt --reduce-pdf archivo.pdf`, argparse asigna `archivo.pdf`
    # a `args.reduce_pdf` por ser `nargs="?"`. Lo recuperamos como `args.file`.
    if (
        args.file is None
        and args.reduce_pdf is not None
        and args.reduce_pdf not in {"screen", "print"}
    ):
        args.file = Path(args.reduce_pdf)
        args.reduce_pdf = "print"

    if args.reduce_pdf is not None and args.reduce_pdf not in {"screen", "print"}:
        print(
            f"yolt: perfil de --reduce-pdf no válido: {args.reduce_pdf!r} (use 'screen' o 'print')",
            file=sys.stderr,
        )
        return 2

    if args.file is None:
        # `--strict` lo activa para esta ejecución; si no, se respeta la
        # preferencia guardada en la webapp (configurable en Ajustes) para que persista.
        from yoltech.webapp.user_settings import load_mask_amounts, load_strict_mode

        return _serve(
            strict_mode=args.strict or load_strict_mode(),
            mask_amounts=args.mask_amounts or load_mask_amounts(),
            check_updates=not args.no_update_check,
        )

    if not args.file.exists():
        print(f"yolt: no se encontró el archivo de entrada: {args.file}", file=sys.stderr)
        return 2

    # ``--mask-amounts`` lo activa para esta ejecución; si no, se respeta la
    # opción guardada en Configuración, para que quien la marcó en la app obtenga
    # la misma salida desde la terminal. A diferencia de ``--strict``, que solo
    # controla la descarga de un documento ya procesado, esta opción cambia la
    # detección, por eso la preferencia guardada también debe llegar a la CLI.
    from yoltech.webapp.user_settings import (
        load_mask_amounts,
        load_pdf_reduce_enabled,
        load_pdf_reduce_profile,
    )

    if args.reduce_pdf is not None or args.reduce_ppi is not None or args.reduce_quality is not None:
        try:
            pdf_reduce_cfg = config_from_cli(
                args.reduce_pdf,
                ppi=args.reduce_ppi,
                quality=args.reduce_quality,
                enabled=True,
            )
        except ValueError as exc:
            print(f"yolt: {exc}", file=sys.stderr)
            return 2
    elif load_pdf_reduce_enabled():
        pdf_reduce_cfg = config_for_profile(load_pdf_reduce_profile(), enabled=True)
    else:
        pdf_reduce_cfg = PdfReduceConfig(enabled=False)

    session = Session.new(
        YoltechConfig(
            strict_mode=args.strict,
            mask_amounts=args.mask_amounts or load_mask_amounts(),
            pdf_reduce=pdf_reduce_cfg,
        )
    )
    try:
        output_path = args.output or _default_output(args.file)
        result = process_document(
            file_path=args.file,
            session=session,
            config=session.config,
            output_path=output_path,
        )
    except YoltechError as exc:
        print(f"yolt: {exc}", file=sys.stderr)
        return 1

    # Se imprimen bloqueen o no. Una advertencia de riesgo es la forma en que la herramienta
    # indica que dejó algo visible: ``AMOUNT_CURRENCY_UNSUPPORTED`` y ``AMOUNT_FIGURE_NOT_MASKED``
    # existen para eso. Imprimirlas solo dentro de la rama de bloqueo hacía que una ejecución
    # sin ``--strict`` terminara con código 0 y solo el mensaje "wrote ...", así que un usuario
    # de la CLI liberaba una cifra que la herramienta ya había marcado como no enmascarada.
    # La webapp las muestra en el banner; en la CLI, el banner es stderr.
    serious = [warning for warning in result.warnings if warning.tier in {"risky", "unsafe"}]
    for warning in serious:
        print(f"  [{warning.tier}] {warning.code}: {warning.message}", file=sys.stderr)

    if result.blocks_download(strict=session.config.strict_mode):
        print(
            "yolt: las advertencias bloquean la descarga en el modo actual",
            file=sys.stderr,
        )
        output_path.unlink(missing_ok=True)
        return 3

    n = len(result.entities)
    summary = f"{n} entidad{'' if n == 1 else 'es'} reemplazada{'' if n == 1 else 's'}"
    report = result.pdf_reduce_report
    if report is not None:
        if report.applied:
            summary += (
                f"; PDF reducido de {format_bytes_es(report.bytes_before)} "
                f"a {format_bytes_es(report.bytes_after)}, -{report.saved_percent:.1f}%"
            )
        else:
            summary += (
                f"; el PDF ya tenía el menor tamaño posible: "
                f"{format_bytes_es(report.bytes_before)}"
            )
    print(f"yolt: se escribió {output_path} ({summary})")
    return 0


def _serve_cmd(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="yolt serve")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="activa el modo estricto (las advertencias de riesgo bloquean la descarga)",
    )
    parser.add_argument(
        "--mask-amounts",
        action="store_true",
        help="enmascara los montos monetarios con símbolo de moneda (desactivado por defecto)",
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="desactiva la consulta de actualizaciones de la webapp al iniciar",
    )
    parser.add_argument(
        "--reduce-pdf",
        nargs="?",
        const="print",
        default=None,
        metavar="PERFIL",
        help="reduce el tamaño del PDF testado (perfiles: print o screen; por defecto print)",
    )
    parser.add_argument(
        "--reduce-ppi",
        type=float,
        default=None,
        metavar="PPI",
        help="resolución objetivo en PPI (9-1600) para reducir imágenes en PDF",
    )
    parser.add_argument(
        "--reduce-quality",
        type=int,
        default=None,
        metavar="CALIDAD",
        help="calidad JPEG (1-100) para imágenes en color y grises al reducir PDF",
    )
    args = parser.parse_args(argv)
    # Cada bandera activa su opción solo para esta ejecución; si no, se respeta la
    # preferencia guardada en la webapp (se cambia en Ajustes) para que sobreviva a los reinicios.
    from yoltech.webapp.user_settings import load_mask_amounts, load_strict_mode

    return _serve(
        port=args.port,
        strict_mode=args.strict or load_strict_mode(),
        mask_amounts=args.mask_amounts or load_mask_amounts(),
        check_updates=not args.no_update_check,
    )


def _serve(
    *,
    port: int | None = None,
    strict_mode: bool = False,
    mask_amounts: bool = False,
    check_updates: bool = True,
) -> int:
    import uvicorn

    from yoltech.webapp.app import create_app

    if port is None:
        port = _free_port()
    app = create_app(
        strict_mode=strict_mode,
        mask_amounts=mask_amounts,
        check_updates=check_updates,
    )
    app.state.port = port
    app.state.pid_file = _PID_FILE
    state = app.state.session_manager.current()

    _PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    _write_pid_file()
    url = f"http://127.0.0.1:{port}/?t={state.token}"
    print(f"yolt: sirviendo en {url}", file=sys.stderr)
    _open_browser_async(url)
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        _PID_FILE.unlink(missing_ok=True)
        app.state.session_manager.cleanup()
    return 0


def _stop() -> int:
    if not _PID_FILE.exists():
        print("yolt: no se encontró el archivo PID de un servidor en ejecución", file=sys.stderr)
        return 1
    pid_info = _read_pid_file()
    if pid_info is None:
        print("yolt: archivo PID no válido", file=sys.stderr)
        return 1
    pid, expected_start_time = pid_info
    if not _is_expected_server_process(pid, expected_start_time=expected_start_time):
        print(
            "yolt: el archivo PID no apunta a un servidor de yolt",
            file=sys.stderr,
        )
        return 1
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _PID_FILE.unlink(missing_ok=True)
        print("yolt: no se encontró ningún proceso de servidor en ejecución", file=sys.stderr)
        return 1
    return 0


def _write_pid_file() -> None:
    pid = os.getpid()
    payload = {
        "pid": pid,
        "process_start_time": _process_start_time(pid),
        "argv": sys.argv,
        "kind": "yolt-server",
    }
    _PID_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _read_pid_file() -> tuple[int, str | None] | None:
    raw = _PID_FILE.read_text(encoding="utf-8").strip()
    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError:
        try:
            return int(raw), None
        except ValueError:
            return None

    if isinstance(payload, int):
        return payload, None
    if not isinstance(payload, dict):
        return None

    try:
        pid = int(payload["pid"])
    except (KeyError, TypeError, ValueError):
        return None

    start_time = payload.get("process_start_time")
    return pid, start_time if isinstance(start_time, str) and start_time else None


def _is_expected_server_process(pid: int, *, expected_start_time: str | None = None) -> bool:
    current_start_time = _process_start_time(pid)
    if expected_start_time is not None:
        if current_start_time is None or current_start_time != expected_start_time:
            return False

    cmdline = _process_cmdline(pid).casefold()
    if not cmdline:
        return False
    if "yolt" not in cmdline and "yoltech.cli" not in cmdline:
        return False
    if " stop" in cmdline:
        return False
    if " serve" in cmdline:
        return True
    return expected_start_time is not None


def _process_cmdline(pid: int) -> str:
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    try:
        if proc_cmdline.exists():
            return (
                proc_cmdline.read_bytes()
                .replace(b"\x00", b" ")
                .decode(
                    "utf-8",
                    errors="replace",
                )
            )
    except OSError:
        pass

    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _process_start_time(pid: int) -> str | None:
    proc_stat = Path(f"/proc/{pid}/stat")
    try:
        if proc_stat.exists():
            tail = proc_stat.read_text(encoding="utf-8").rsplit(") ", 1)[1]
            fields = tail.split()
            return fields[19]
    except (IndexError, OSError):
        pass

    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _open_browser_async(url: str) -> None:
    def _open() -> None:
        time.sleep(0.2)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_open, daemon=True).start()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
