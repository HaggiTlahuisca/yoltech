# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Autoprueba de extremo a extremo que se ejecuta desde dentro del bundle ensamblado de la app para Mac."""

from __future__ import annotations

import importlib
import importlib.util
import sys
import tempfile
from pathlib import Path
from typing import Any

PROBE_TEXT = "probe.user@example.com"
PROBE_TOKEN = "[EMAIL_1]"
EXPECTED_LINGUA_LANGUAGES = frozenset({"es"})


class _ProbeDetector:
    name = "mac_app_smoke_probe"
    enabled_by_default = True
    requires_language: list[str] | None = None

    def __init__(self) -> None:
        from yoltech.core.models import TokenType

        self.token_type = TokenType.EMAIL

    def detect(self, blocks: list[Any], context: dict[str, Any]) -> list[Any]:
        del context
        from yoltech.core.models import Entity, TextSpan, TokenType

        entities = []
        for block in blocks:
            start = block.text.find(PROBE_TEXT)
            if start >= 0:
                entities.append(
                    Entity(
                        type=TokenType.EMAIL,
                        text=PROBE_TEXT,
                        span=TextSpan(
                            block_id=block.block_id,
                            start=start,
                            end=start + len(PROBE_TEXT),
                        ),
                        detector=self.name,
                    )
                )
        return entities


def _module_available(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _lingua_languages() -> list[str]:
    from lingua import Language

    return sorted(language.iso_code_639_1.name.lower() for language in Language.all())


def _gliner_model_ready() -> bool:
    from yoltech.core.language.base import NoOpNER
    from yoltech.core.language.packs.spanish.pack import SpanishPack

    return not isinstance(SpanishPack.ner_model_loader(), NoOpNER)


def _rapidocr_ready() -> bool:
    from yoltech.core.ocr.runtime import require_rapidocr

    try:
        require_rapidocr()
    except Exception:  # la sonda informa del estado; no debe propagar el fallo
        return False
    return True


def _translations_ready() -> bool:
    from gettext import GNUTranslations

    from yoltech.webapp.i18n import get_catalog

    spanish = get_catalog("es")
    return isinstance(spanish, GNUTranslations) and spanish.gettext("preview.original") == "Original"


def _phone_runtime_ready() -> bool:
    import phonenumbers

    matches = list(phonenumbers.PhoneNumberMatcher("Call +1 202-555-0147", "US"))
    return (
        len(matches) == 1
        and phonenumbers.format_number(
            matches[0].number,
            phonenumbers.PhoneNumberFormat.E164,
        )
        == "+12025550147"
    )


def run_smoke_check(config_path: Path) -> dict[str, Any]:
    return _run_smoke_check(config_path)


def _run_smoke_check(config_path: Path) -> dict[str, Any]:
    from yoltech.core.pdf_backends import resolve_pdf_backend
    from yoltech.mac_app.backend import apply_runtime_config
    from yoltech.webapp.app import create_app

    settings = apply_runtime_config(config_path)
    backend = resolve_pdf_backend(settings)
    app = create_app(strict_mode=False, check_updates=False)
    try:
        detector_count = len(app.state.detector_registry.all())
        app_version = app.state.app_version
    finally:
        app.state.session_manager.cleanup()

    webapp_root = Path(__file__).resolve().parents[1] / "webapp"
    web_resources_ready = all(
        path.is_file()
        for path in (
            webapp_root / "templates" / "base.html",
            webapp_root / "templates" / "upload.html",
            webapp_root / "static" / "app.css",
            webapp_root / "static" / "htmx.min.js",
        )
    )
    lingua_languages = _lingua_languages()
    gliner_model_ready = _gliner_model_ready()
    rapidocr_ready = _rapidocr_ready()
    translations_ready = _translations_ready()
    phone_runtime_ready = _phone_runtime_ready()
    process_report = _process_probe_pdf(backend)
    report: dict[str, Any] = {
        "distribution": settings.distribution,
        "backend": settings.backend,
        "allow_fallback": settings.allow_fallback,
        "pymupdf_installed": _module_available("pymupdf"),
        "babel_installed": _module_available("babel"),
        "pymupdf_imported": "pymupdf" in sys.modules,
        "babel_imported": "babel" in sys.modules,
        "web_resources_ready": web_resources_ready,
        "detector_count": detector_count,
        "app_version": app_version,
        "lingua_languages": lingua_languages,
        "gliner_model_ready": gliner_model_ready,
        "rapidocr_ready": rapidocr_ready,
        "translations_ready": translations_ready,
        "phone_runtime_ready": phone_runtime_ready,
        **process_report,
    }
    report["passed"] = (
        report["distribution"] == "mac-app-lab"
        and report["backend"] == "pdf_oxide_pikepdf"
        and report["allow_fallback"] is False
        and report["pymupdf_installed"] is False
        and report["babel_installed"] is False
        and report["pymupdf_imported"] is False
        and report["babel_imported"] is False
        and report["web_resources_ready"] is True
        and report["detector_count"] > 0
        and report["app_version"] != "0.0.0"
        and set(report["lingua_languages"]) == EXPECTED_LINGUA_LANGUAGES
        and report["gliner_model_ready"] is True
        and report["rapidocr_ready"] is True
        and report["translations_ready"] is True
        and report["phone_runtime_ready"] is True
        and report["processed"] is True
        and report["output_created"] is True
        and report["token_found"] is True
        and report["source_absent"] is True
        and report["webapp_pdf_path_ready"] is True
    )
    return report


def _process_probe_pdf(backend: Any) -> dict[str, Any]:
    from yoltech.core.detection import DetectorRegistry
    from yoltech.core.models import YoltechConfig, Session
    from yoltech.core.pipeline import process_document
    from yoltech.webapp.routes.processing_helpers import output_path_for_upload, parse_document

    with tempfile.TemporaryDirectory(prefix="yoltech-mac-smoke-") as tmp:
        workdir = Path(tmp)
        source = workdir / "probe.pdf"
        output = workdir / "probe_yoltech_testado.pdf"
        _create_probe_pdf(source)

        preview_parsed = parse_document(source)
        preview_output = output_path_for_upload(source, format_=preview_parsed.format)
        webapp_pdf_path_ready = preview_parsed.format == "pdf" and preview_output.suffix == ".pdf"

        registry = DetectorRegistry()
        registry.register(_ProbeDetector())
        result = process_document(
            file_path=source,
            session=Session.new(YoltechConfig()),
            config=YoltechConfig(),
            output_path=output,
            detectors=registry,
        )
        extracted_text = _extract_pdf_text(output)
        forbidden = PROBE_TEXT.encode("utf-8")
        stream_chunks = _pdf_stream_chunks(output)
        source_absent = forbidden not in output.read_bytes() and all(
            forbidden not in chunk for chunk in stream_chunks
        )
        return {
            "processed": len(result.entities) == 1,
            "output_created": output.is_file() and output.stat().st_size > 0,
            "token_found": PROBE_TOKEN in extracted_text,
            "source_absent": source_absent and PROBE_TEXT not in extracted_text,
            "entity_count": len(result.entities),
            "webapp_pdf_path_ready": webapp_pdf_path_ready,
        }


def _create_probe_pdf(path: Path) -> None:
    pikepdf = importlib.import_module("pikepdf")

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(300, 100))
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page.Resources = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    page.Contents = pdf.make_stream(
        f"BT /F1 12 Tf 20 50 Td (Contact {PROBE_TEXT}) Tj ET".encode("ascii")
    )
    pdf.save(path)


def _extract_pdf_text(path: Path) -> str:
    PdfDocument = importlib.import_module("pdf_oxide").PdfDocument

    doc = PdfDocument(str(path))
    try:
        return "\n".join(doc.extract_text(page_idx) for page_idx in range(int(doc.page_count)))
    finally:
        close = getattr(doc, "close", None)
        if callable(close):
            close()


def _pdf_stream_chunks(path: Path) -> list[bytes]:
    pikepdf = importlib.import_module("pikepdf")

    chunks: list[bytes] = []
    with pikepdf.open(path) as pdf:
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Stream):
                chunks.append(bytes(obj.read_bytes()))
    return chunks
