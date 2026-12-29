# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Administrador de sesiones en RAM para la aplicación web local (§9)."""
from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, RLock, Thread

from yoltech.core.manual_mask.overrides import ManualOverride
from yoltech.core.models import YoltechConfig, ParsedDocument, ProcessingResult, Session
from yoltech.core.pdf_reduce.presets import config_for_profile
from yoltech.webapp.user_settings import (
    load_mask_amounts,
    load_mask_public_entities,
    load_pdf_black_box,
    load_pdf_reduce_enabled,
    load_pdf_reduce_profile,
    load_strict_mode,
)

# Archivo dentro del directorio de cargas que guarda el PID del proceso dueño.
_OWNER_FILE = "owner.pid"


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        process_query_limited_information = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            # ERROR_ACCESS_DENIED (5): el proceso existe, aunque no podamos consultarlo.
            return ctypes.get_last_error() == 5
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_stale_upload_dirs(prefix: str) -> None:
    """Borra cargas de procesos que ya no existen (cierre forzado, apagado del equipo, terminal cerrada).

    Solo toca directorios cuyo dueño no está vivo; nunca los de otra instancia en ejecución.
    """
    for entry in Path(tempfile.gettempdir()).glob(f"{prefix}*"):
        if not entry.is_dir():
            continue
        try:
            owner_pid = int((entry / _OWNER_FILE).read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            owner_pid = None
        if owner_pid is not None and (owner_pid == os.getpid() or _pid_alive(owner_pid)):
            continue
        shutil.rmtree(entry, ignore_errors=True)


@dataclass
class ProgressState:
    stage_id: str = "parse"
    task_description: str = ""
    status: str = "in_progress"  # "in_progress", "completed", "skipped"
    current: int | float | None = None
    total: int | float | None = None
    entity_count: int = 0


@dataclass
class DocumentSlot:
    doc_id: str
    input_path: Path
    output_path: Path | None = None
    unreduced_output_path: Path | None = None
    pdf_reduce_notice: str | None = None
    parsed: ParsedDocument | None = None
    yoltd_text: str = ""
    result: ProcessingResult | None = None
    manual_overrides: list[ManualOverride] = field(default_factory=list)
    status: str = "pending"
    error: str | None = None
    error_category: str | None = None  # "format" | "password" | "crash"
    error_code: str | None = None
    trace_id: str | None = None  # hex8 for crash category
    processing_task: Thread | None = None
    excluded_tokens: set[str] = field(default_factory=set)
    excluded_surfaces: set[str] = field(default_factory=set)
    # La configuración con la que se INICIÓ este documento. Capturado cuando el procesamiento.
    # Se crea la tarea, antes de analizar y antes de competir por ``processing_lock``.
    # por lo que una configuración cambia durante un análisis largo, una pasada de OCR o una espera detrás de otro
    # document cannot reach a run already under way. Re-processing after a manual mask
    # También lo reutiliza, por lo que un documento mantiene una configuración durante toda su vida.
    config: YoltechConfig | None = None
    progress_state: ProgressState | None = None
    progress_events: list[ProgressState] = field(default_factory=list)

    def update_progress(
        self,
        stage_id: str,
        *,
        task_description: str = "",
        status: str = "in_progress",
        current: int | float | None = None,
        total: int | float | None = None,
        entity_count: int = 0,
    ) -> None:
        state = ProgressState(
            stage_id=stage_id,
            task_description=task_description,
            status=status,
            current=current,
            total=total,
            entity_count=entity_count,
        )
        self.progress_state = state
        self.progress_events.append(state)

    def pop_progress_events(self) -> list[ProgressState]:
        events = list(self.progress_events)
        self.progress_events.clear()
        return events


@dataclass
class SessionState:
    session_id: str
    token: str
    core_session: Session
    documents: dict[str, DocumentSlot] = field(default_factory=dict)
    config: YoltechConfig = field(default_factory=YoltechConfig)
    csrf_token: str = ""
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Serializa el procesamiento de documentos por sesión. Varios documentos en uno
    # Cada sesión se procesa en su propio hilo de demonio, pero se comparte.
    # ``core_session`` (contadores de tokens + dictados de mapeo), cuya mutación en
    # ``TokenManager.assign`` es una lectura-modificación-escritura no atómica. Sólo celebrado
    # alrededor de la llamada de bloqueo ``process_document`` para cargas simultáneas
    # No se puede competir en un estado de token compartido. Ver plano 007.
    # NOTA: solo en proceso: esto protege a un solo trabajador uvicornio. bajo un
    # implementación de varios trabajadores, las sesiones necesitarían fijación de trabajadores o externa
    # cierre; este bloqueo es suficiente para la aplicación local de proceso único.
    processing_lock: Lock = field(default_factory=Lock, repr=False)


class SessionManager:
    """Almacenamiento de sesiones en memoria de un solo usuario.

    La aplicación web MVP-0 es solo local y de proceso único; multiinquilino está fuera de
    alcance. Los archivos cargados viven en un directorio temporal privado y se eliminan el
    restablecer/limpiar.
    """

    def __init__(
        self,
        *,
        upload_dir: Path | None = None,
        upload_dir_prefix: str = "yoltech-webapp-",
    ) -> None:
        self._upload_dir = upload_dir
        self._owns_upload_dir = upload_dir is None
        self._upload_dir_prefix = upload_dir_prefix
        self._state: SessionState | None = None
        self._lock = RLock()

    @property
    def upload_dir(self) -> Path:
        if self._upload_dir is None:
            self._upload_dir = Path(tempfile.mkdtemp(prefix=self._upload_dir_prefix))
            (self._upload_dir / _OWNER_FILE).write_text(str(os.getpid()), encoding="ascii")
        else:
            self._upload_dir.mkdir(parents=True, exist_ok=True)
        return self._upload_dir

    def initialize(
        self,
        *,
        strict_mode: bool = False,
        mask_amounts: bool = False,
        pdf_black_box: bool | None = None,
        mask_public_entities: bool | None = None,
        pdf_reduce_enabled: bool | None = None,
        pdf_reduce_profile: str | None = None,
    ) -> SessionState:
        with self._lock:
            if self._state is not None:
                return self._state
            if self._upload_dir is None:
                sweep_stale_upload_dirs(self._upload_dir_prefix)
            if pdf_black_box is None:
                pdf_black_box = load_pdf_black_box()
            if mask_public_entities is None:
                mask_public_entities = load_mask_public_entities()
            if pdf_reduce_enabled is None:
                pdf_reduce_enabled = load_pdf_reduce_enabled()
            if pdf_reduce_profile is None:
                pdf_reduce_profile = load_pdf_reduce_profile()
            pdf_reduce = config_for_profile(pdf_reduce_profile, enabled=pdf_reduce_enabled)
            config = YoltechConfig(
                strict_mode=strict_mode,
                mask_amounts=mask_amounts,
                pdf_black_box=pdf_black_box,
                mask_public_entities=mask_public_entities,
                pdf_reduce=pdf_reduce,
            )
            self._state = SessionState(
                session_id=self._token(16),
                token=self._token(16),
                core_session=Session.new(config),
                config=config,
                csrf_token=self._token(16),
            )
            return self._state

    @property
    def mask_public_entities(self) -> bool:
        with self._lock:
            if self._state is None:
                return False
            return self._state.config.mask_public_entities

    @mask_public_entities.setter
    def mask_public_entities(self, value: bool) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.mask_public_entities = value

    @property
    def pdf_black_box(self) -> bool:
        with self._lock:
            if self._state is None:
                return False
            return self._state.config.pdf_black_box

    @pdf_black_box.setter
    def pdf_black_box(self, value: bool) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.pdf_black_box = value

    @property
    def pdf_reduce_enabled(self) -> bool:
        with self._lock:
            if self._state is None:
                return True
            return self._state.config.pdf_reduce.enabled

    @pdf_reduce_enabled.setter
    def pdf_reduce_enabled(self, value: bool) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.pdf_reduce.enabled = bool(value)

    @property
    def pdf_reduce_profile(self) -> str:
        with self._lock:
            if self._state is None:
                return "print"
            profile = self._state.config.pdf_reduce.profile
            return profile if profile in {"screen", "print"} else "print"

    @pdf_reduce_profile.setter
    def pdf_reduce_profile(self, value: str) -> None:
        with self._lock:
            if self._state is not None:
                enabled = self._state.config.pdf_reduce.enabled
                self._state.config.pdf_reduce = config_for_profile(value, enabled=enabled)

    @property
    def strict_mode(self) -> bool:
        with self._lock:
            if self._state is None:
                return False
            return self._state.config.strict_mode

    @strict_mode.setter
    def strict_mode(self, value: bool) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.strict_mode = value

    @property
    def mask_amounts(self) -> bool:
        with self._lock:
            if self._state is None:
                return False
            return self._state.config.mask_amounts

    @mask_amounts.setter
    def mask_amounts(self, value: bool) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.mask_amounts = value

    @property
    def custom_masks(self):
        with self._lock:
            if self._state is None:
                return YoltechConfig().custom_masks.model_copy(deep=True)
            return self._state.config.custom_masks.model_copy(deep=True)

    def set_custom_masks(self, custom_masks) -> None:
        with self._lock:
            if self._state is not None:
                self._state.config.custom_masks = custom_masks

    def current(self) -> SessionState:
        with self._lock:
            if self._state is None:
                raise RuntimeError("session not initialized")
            return self._state

    def reset(self) -> SessionState:
        """Restablecimiento completo: nuevo session_id + nuevo token + nuevo csrf. Utilizado por personas que llaman JSON.

        La nueva sesión hereda las PREFERENCIAS de detección en lugar de la clase de datos.
        valores predeterminados. El reinicio borra los documentos y rota las credenciales; es
        no es una solicitud para cambiar lo que se enmascara y reconstruir a partir de código fijo
        los valores predeterminados lo convirtieron en uno. Con ``mask_amounts`` guardado como activado, un JSON
        ``POST /session/reset`` dejó ``settings.json`` y sigue diciendo que las cantidades son
        enmascarados mientras la sesión en vivo había dejado de enmascararlos silenciosamente: un guardado
        preferencia de privacidad que ya no se aplica y nada en la interfaz de usuario lo dice.

        ``strict_mode`` se corrige de la misma manera en la misma confirmación, deliberadamente. su
        El efecto visible es más leve (solo vuelve a habilitar un botón de descarga), pero dos
        configuraciones adyacentes que se comportan de manera diferente en una llamada es la forma en que esta clase de error
        sobrevive a una revisión. Nada fijó el antiguo comportamiento: el código
        ``strict_mode=False`` data de la primera confirmación de la aplicación web sin prueba ni
        comentario, y ninguna prueba afirma que el modo estricto está desactivado después de un reinicio.
        """
        with self._lock:
            previous = self._state
            preferences = self._preferences()
            self._remove_upload_dir()
            self._state = None
            state = self.initialize(**preferences)
            if previous is not None:
                # Los datos personalizados y el mapeo de tokens duran toda la sesión: solo se
                # borran al salir de la aplicación (``cleanup``). Rotar credenciales no debe
                # hacer que la persona usuaria pierda sus ajustes ni reinicie la numeración.
                state.config.custom_masks = previous.config.custom_masks.model_copy(deep=True)
                state.core_session = previous.core_session
                state.core_session.config = state.config
            return state

    def _preferences(self) -> dict[str, object]:
        """Las preferencias de detección que debe heredar una sesión reconstruida.

        La sesión LIVE es la fuente de la verdad, no ``settings.json``, porque es
        el único lugar que lleva cada entrada: los valores persistentes se pliegan en
        inicio (``cli/__main__.py``, ``mac_app/backend.py``), cada alternancia en la interfaz de usuario
        escribe el archivo *y* la sesión, y ``serve --strict`` /
        ``serve --mask-amounts`` establece la sesión para esa ejecución SIN persistir.
        Por lo tanto, leer el archivo eliminaría el indicador CLI en la primera
        reinicio: la misma regresión silenciosa a través de una puerta diferente.

        Los valores persistentes son la alternativa para un reinicio después de ``cleanup()``, cuando
        no queda ninguna sesión para leer.
        """
        state = self._state
        if state is not None:
            profile = state.config.pdf_reduce.profile
            return {
                "strict_mode": state.config.strict_mode,
                "mask_amounts": state.config.mask_amounts,
                "pdf_black_box": state.config.pdf_black_box,
                "mask_public_entities": state.config.mask_public_entities,
                "pdf_reduce_enabled": state.config.pdf_reduce.enabled,
                "pdf_reduce_profile": profile if profile in {"screen", "print"} else "print",
            }
        return {
            "strict_mode": load_strict_mode(),
            "mask_amounts": load_mask_amounts(),
            "pdf_black_box": load_pdf_black_box(),
            "mask_public_entities": load_mask_public_entities(),
            "pdf_reduce_enabled": load_pdf_reduce_enabled(),
            "pdf_reduce_profile": load_pdf_reduce_profile(),
        }

    def clear_documents(self) -> SessionState:
        """Borre los documentos procesados ​​pero mantenga el mismo token de sesión y csrf.

        Usado por el botón "Borrar" del navegador para que la página pueda conservar su ?t=TOKEN
        URL válida después del intercambio. La sesión de la aplicación web es lógicamente la misma;
        sólo se vacían las ranuras para documentos y las cargas en el disco. la carga
        El directorio se recrea de forma perezosa en la siguiente carga a través de `upload_dir`.
        propiedad.
        """
        with self._lock:
            state = self.current()
            state.documents.clear()
            self._remove_upload_dir()
            return state

    def new_doc_slot(self, input_path: Path) -> DocumentSlot:
        with self._lock:
            state = self.current()
            slot = DocumentSlot(doc_id=self._token(8), input_path=input_path)
            state.documents[slot.doc_id] = slot
            return slot

    def cleanup(self) -> None:
        with self._lock:
            self._remove_upload_dir()
            self._state = None

    def _remove_upload_dir(self) -> None:
        upload_dir = self._upload_dir
        if upload_dir is not None and upload_dir.exists():
            shutil.rmtree(upload_dir, ignore_errors=True)
        if self._owns_upload_dir:
            self._upload_dir = None
        elif upload_dir is not None:
            upload_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _token(nbytes: int) -> str:
        import secrets

        return secrets.token_hex(nbytes)
