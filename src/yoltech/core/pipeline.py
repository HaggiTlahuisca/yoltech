# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Orquestador del pipeline: ver la especificación técnica, §4."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from yoltech.core.coverage import scan_docx, scan_html, scan_rtf, scan_xlsx
from yoltech.core.custom_mask import find_custom_entities
from yoltech.core.detection import DetectorRegistry, resolve_conflicts
from yoltech.core.detection.email_detector import EmailDetector
from yoltech.core.detection.ner_base import _NerDetectorBase
from yoltech.core.detection.phone_detector import PhoneDetector
from yoltech.core.detection.regex_detectors import (
    AmountDetector,
    CardDetector,
    CLABEDetector,
    CryptoSecretDetector,
    CryptoTxHashDetector,
    CryptoWalletDetector,
    CURPDetector,
    DateDetector,
    InstitutionDetector,
    OfficialRefDetector,
    RFCMxDetector,
    UrlDetector,
)
from yoltech.core.detection.regex_detectors.amount_detector import (
    markers_over_a_visible_figure,
    unsupported_currency_markers,
)
from yoltech.core.errors import UnsupportedFormatError
from yoltech.core.language.detection import detect_language_hint
from yoltech.core.language.packs.registry import default_registry
from yoltech.core.manual_mask.apply import materialize
from yoltech.core.manual_mask.overrides import ManualOverride
from yoltech.core.metadata import (
    DocxMetadataCleaner,
    MetadataCleaner,
    XlsxMetadataCleaner,
)
from yoltech.core.models import (
    YoltechConfig,
    Entity,
    ParsedDocument,
    PdfReduceReport,
    ProcessingResult,
    Session,
    Warning_,
)
from yoltech.core.pdf_reduce.optimizer import reduce_pdf_file
from yoltech.core.barcodes import (
    barcode_scan_failed,
    reset_barcode_scan_status,
    scan_code_warnings,
)
from yoltech.core.parsers._plain_text import PlainTextFormat
from yoltech.core.parsers.docx_parser import DocxParser
from yoltech.core.parsers.format_detection import detect_format
from yoltech.core.parsers.html_parser import HtmlParser
from yoltech.core.parsers.plain_text_parser import PlainTextParser
from yoltech.core.parsers.rtf_parser import RtfParser
from yoltech.core.parsers.xlsx_parser import XlsxParser
from yoltech.core.pdf_backends import resolve_pdf_backend
from yoltech.core.tokens.canonical import normalize_to_canonical_key
from yoltech.core.tokens.manager import TokenManager
from yoltech.core.writers.output_paths import writer_for_format


def _default_registry() -> DetectorRegistry:
    reg = DetectorRegistry()
    for pack in default_registry().all_packs():
        for detector in pack.ner_detectors:
            reg.register(detector)
    reg.register(DateDetector())
    reg.register(CardDetector())
    reg.register(RFCMxDetector())
    reg.register(CURPDetector())
    reg.register(CLABEDetector())
    reg.register(CryptoWalletDetector())
    reg.register(CryptoTxHashDetector())
    reg.register(CryptoSecretDetector())
    reg.register(EmailDetector())
    reg.register(UrlDetector())
    reg.register(PhoneDetector())
    reg.register(InstitutionDetector())
    reg.register(OfficialRefDetector())
    # Opcional: se autorregula con ``YoltechConfig.mask_amounts`` y no devuelve nada
    # a menos que esté activado, así que registrarlo sin condición es seguro.
    reg.register(AmountDetector())
    return reg


def _context_for_detector(
    detector: object,
    context: dict[str, Any],
    pack_registry: Any,
) -> dict[str, Any]:
    if not isinstance(detector, _NerDetectorBase):
        return context
    pack = pack_registry.for_code(detector._lang_code)
    if pack is None:
        return context
    return {**context, "pack": pack}


def _no_format_warnings(_path: Path) -> list[Warning_]:
    return []


def process_document(
    *,
    file_path: Path,
    session: Session,
    config: YoltechConfig,
    output_path: Path,
    detectors: DetectorRegistry | None = None,
    manual_overrides: list[ManualOverride] | None = None,
    excluded_surfaces: set[str] | None = None,
    excluded_tokens: set[str] | None = None,
    require_language_models: bool = False,
    progress_callback: Callable[..., None] | None = None,
    parsed_callback: Callable[[ParsedDocument], None] | None = None,
) -> ProcessingResult:
    started = time.monotonic()

    def _notify(stage_id: str, desc: str = "", current: int | float | None = None, total: int | float | None = None, count: int = 0) -> None:
        if progress_callback is not None:
            try:
                progress_callback(stage_id, desc, current, total, count)
            except Exception:
                pass

    _notify("parse", "Leyendo y analizando estructura del documento...")

    fmt = detect_format(file_path)
    if fmt == "docx":
        parser = DocxParser()
        writer = writer_for_format(fmt, file_path.suffix)
        metadata_cleaner: MetadataCleaner | None = DocxMetadataCleaner()
        scan_coverage: Callable[[Path], list[Warning_]] = scan_docx
        should_detect_language = True
    elif fmt == "xlsx":
        parser = XlsxParser()
        writer = writer_for_format(fmt, file_path.suffix)
        metadata_cleaner = XlsxMetadataCleaner()
        scan_coverage = scan_xlsx
        should_detect_language = True
    elif fmt == "pdf":
        pdf_backend = resolve_pdf_backend()
        parser = pdf_backend.create_parser()
        writer = pdf_backend.create_writer()
        metadata_cleaner = None
        scan_coverage = pdf_backend.scan_coverage
        should_detect_language = True
    elif fmt in {"txt", "md", "csv"}:
        parser = PlainTextParser(cast(PlainTextFormat, fmt))
        writer = writer_for_format(fmt, file_path.suffix)
        metadata_cleaner = None
        scan_coverage = _no_format_warnings
        should_detect_language = True
    elif fmt == "html":
        parser = HtmlParser()
        writer = writer_for_format(fmt, file_path.suffix)
        metadata_cleaner = None
        scan_coverage = scan_html
        should_detect_language = True
    elif fmt == "rtf":
        parser = RtfParser()
        writer = writer_for_format(fmt, file_path.suffix)
        metadata_cleaner = DocxMetadataCleaner()
        scan_coverage = scan_rtf
        should_detect_language = True
    else:
        raise UnsupportedFormatError(f"{file_path}: formato no compatible {fmt!r}")

    if hasattr(parser, "parse_with_progress") and callable(getattr(parser, "parse_with_progress")):
        parsed = parser.parse_with_progress(file_path, progress_callback=_notify)
    else:
        parsed = parser.parse(file_path)

    parsed.warnings.extend(scan_coverage(file_path))
    if fmt != "pdf":
        parsed.warnings.extend(scan_code_warnings(file_path, fmt))

    language_hint = detect_language_hint(parsed.text_blocks) if should_detect_language else None
    if language_hint:
        parsed.language_hint = language_hint
        parsed.warnings.append(
            Warning_(
                code="LANGUAGE_HINT",
                message=f"Pista de idioma del documento detectada: {language_hint}",
                )
            )

    if parsed_callback is not None:
        parsed_callback(parsed)

    _notify("detect_dict", "Analizando patrones y expresiones regulares...", count=0)
    registry = detectors or _default_registry()

    pack_registry = default_registry()
    if require_language_models and language_hint:
        hinted_codes = tuple(part for part in language_hint.split("+") if part)
        missing_models = tuple(
            code
            for code in hinted_codes
            if (pack := pack_registry.for_code(code)) is not None
            and pack.ner_model_loader is not None
            and not pack.is_available()
        )
        if missing_models:
            parsed.warnings.append(
                Warning_(
                    code="LANGUAGE_MODEL_UNAVAILABLE",
                    message=(
                        "Modelo de idioma no disponible para: "
                        f"{', '.join(missing_models)}. Solo se usa detección por patrones."
                    ),
                    tier="risky",
                )
            )

    _notify("ner", "Ejecutando análisis de entidades locales...", count=0)
    raw_entities: list[Entity] = []
    context: dict[str, Any] = {
        "language_hint": language_hint,
        "config": config,
        "source_format": parsed.format,
    }
    solo_personalizados = (
        config.custom_masks.enabled and config.custom_masks.mode == "custom"
    )
    detectores = [] if solo_personalizados else registry.active(config)
    for detector in detectores:
        found = detector.detect(
            parsed.text_blocks,
            context=_context_for_detector(detector, context, pack_registry),
        )
        raw_entities.extend(found)
        if found:
            _notify("ner", "Analizando entidades de lenguaje...", count=len(raw_entities))

    if config.custom_masks.enabled and config.custom_masks.mode in {"custom", "combined"}:
        custom_entities = find_custom_entities(parsed, config.custom_masks)
        raw_entities.extend(custom_entities)
        if custom_entities:
            _notify("ner", "Aplicando datos personalizados...", count=len(raw_entities))

    if manual_overrides:
        raw_entities.extend(materialize(manual_overrides))

    _notify("resolve", "Resolviendo coincidencias y asignando etiquetas...", count=len(raw_entities))
    approved_visible: list[Entity] = []
    if excluded_tokens:
        by_key = session.mapping.by_key
        revealed = [
            entity
            for entity in raw_entities
            if entity.detector != "manual_override"
            and by_key.get(normalize_to_canonical_key(entity)) in excluded_tokens
        ]
        revealed_ids = {id(entity) for entity in revealed}
        approved_visible.extend(revealed)
        raw_entities = [entity for entity in raw_entities if id(entity) not in revealed_ids]
    if excluded_surfaces:
        excluded = [
            entity
            for entity in raw_entities
            if entity.text in excluded_surfaces and entity.detector != "manual_override"
        ]
        approved_visible.extend(excluded)
        excluded_ids = {id(entity) for entity in excluded}
        raw_entities = [entity for entity in raw_entities if id(entity) not in excluded_ids]

    entities = resolve_conflicts(raw_entities)
    _notify("resolve", "Resolución de coincidencias completada", count=len(entities))

    # El detector de montos solo enmascara los marcadores de moneda que conoce, y un marcador
    # fuera de ese conjunto significa que la cifra queda VISIBLE. Es deliberado (ver
    # ``amount_detector._ISO_CODES``), pero el silencio al respecto no lo es: la casilla de Configuración
    # solo dice "Enmascarar montos monetarios", así que un abogado que la active para un
    # contrato turco o saudí no obtendría nada enmascarado y ningún aviso.
    # Una advertencia sin duplicados por documento, que lista solo los MARCADORES; una cifra en bruto
    # nunca debe llegar a una advertencia, que se muestra en la interfaz y en el registro de auditoría
    # (aislamiento de PII, AGENTS.md / especificación técnica §20).
    #
    # ``risky`` en lugar de ``informational`` porque el documento parece tachado y no lo está,
    # y ese nivel también bloquea la descarga en modo estricto.
    #
    # Dos preguntas, un solo código. La primera es el hueco de vocabulario (un marcador fuera del
    # conjunto soportado). La segunda es FAIL-CLOSED: un marcador que SÍ soportamos, sobre un tramo
    # cuyos dígitos nadie enmascaró: un separador que la gramática rechaza, un rango mal formado,
    # o una forma que aún no se previó. Se pregunta después de resolver conflictos, porque una fecha o
    # un identificador que cubra esos dígitos significa que nada queda visible y no hay nada
    # que reportar.
    if config.mask_amounts and not solo_personalizados:
        # "Cubierto" para este fin significa "no es una cifra visible sin explicar", por eso
        # abarca tanto lo enmascarado como lo que el usuario desenmascaró deliberadamente.
        masked_spans: dict[str, list[tuple[int, int]]] = {}
        for entity in (*entities, *approved_visible):
            masked_spans.setdefault(entity.span.block_id, []).append(
                (entity.span.start, entity.span.end)
            )
        # DOS códigos, porque uno tendría que mentir sobre la razón de uno de los dos
        # casos. Un solo `AMOUNT_CURRENCY_UNSUPPORTED` reportó "USD" (una moneda que
        # SÍ está soportada) como no soportada siempre que la cifra junto a ella quedaba sin enmascarar por
        # otra razón. Mismo nivel y misma consecuencia; diagnóstico distinto, para que quien
        # lo persiga no sea enviado al lugar equivocado.
        if unsupported := unsupported_currency_markers(parsed.text_blocks):
            parsed.warnings.append(
                Warning_(
                    code="AMOUNT_CURRENCY_UNSUPPORTED",
                    message=(
                        "Hay cifras junto a códigos de moneda que la herramienta no reconoce "
                        f"({', '.join(unsupported)}); esas cifras podrían seguir visibles. "
                        "Revíselas y, de ser necesario, oculte las cifras manualmente."
                    ),
                    tier="risky",
                )
            )
        if visible := markers_over_a_visible_figure(parsed.text_blocks, masked_spans):
            parsed.warnings.append(
                Warning_(
                    code="AMOUNT_FIGURE_NOT_MASKED",
                    message=(
                        "La moneda sí está reconocida "
                        f"({', '.join(visible)}), pero quedó visible al menos una cifra junto a ella "
                        "porque su formato no se pudo enmascarar. "
                        "Revise el documento y oculte esa cifra manualmente."
                    ),
                    tier="risky",
                )
            )

    # resolve_conflicts ordena por block_id como cadena de texto, así que "line/10" y
    # "body/p_10" quedan antes que "line/2" / "body/p_2". Se reordena según el orden
    # del documento que da el parser, para que las entidades de primera aparición reciban los números de token más bajos.
    block_order = {block.block_id: idx for idx, block in enumerate(parsed.text_blocks)}
    entities.sort(key=lambda e: (block_order.get(e.span.block_id, len(block_order)), e.span.start))

    token_manager = TokenManager()
    # Una Session sobrevive a una sola ejecución: la webapp vuelve a procesar el mismo documento después de cada
    # máscara manual, y `by_key` debe persistir para que los números de token sigan estables. El
    # conteo de ocurrencias NO debe persistir: describe la salida que se está escribiendo ahora. Si se
    # acumulara, un nombre enmascarado en cinco lugares se reportaría como doce tras algunas re-ejecuciones.
    session.mapping.occurrence_counts.clear()
    mapping: dict[Entity, str] = {}
    for entity in entities:
        mapping[entity] = token_manager.assign(entity, session)

    _notify("write", "Generando documento anonimizado...", count=len(entities))
    write_kwargs: dict[str, Any] = {}
    if fmt == "pdf":
        write_kwargs["black_box"] = config.pdf_black_box
    reset_barcode_scan_status()
    writer.write(
        input_path=file_path,
        parsed=parsed,
        mapping=mapping,
        output_path=output_path,
        **write_kwargs,
    )
    if barcode_scan_failed():
        parsed.warnings.append(
            Warning_(
                code="BARCODE_SCAN_FAILED",
                message=(
                    "No se pudieron revisar todos los códigos QR o de barras del documento. "
                    "El archivo fue generado, pero revise manualmente sus códigos y los registros "
                    "de Yoltech para obtener el detalle técnico."
                ),
                tier="risky",
            )
        )
    if metadata_cleaner is not None:
        metadata_cleaner.clean(output_path)
    _notify("write", "Documento generado exitosamente", count=len(entities))

    pdf_reduce_report: PdfReduceReport | None = None
    if fmt == "pdf" and config.pdf_reduce.enabled:
        _notify(
            "reduce_pdf",
            "Optimizando y reduciendo tamaño del PDF anonimizado...",
            count=len(entities),
        )
        pdf_reduce_report = reduce_pdf_file(
            output_path,
            output_path,
            config=config.pdf_reduce,
            progress_callback=lambda _stage, msg: _notify(
                "reduce_pdf", msg, count=len(entities)
            ),
        )
        if pdf_reduce_report.applied:
            _notify("reduce_pdf", "Tamaño del PDF reducido exitosamente", count=len(entities))
        else:
            _notify("reduce_pdf", "Se conservó el PDF testado sin cambios", count=len(entities))

    metrics: dict[str, Any] = {"duration_ms": int((time.monotonic() - started) * 1000)}
    if pdf_reduce_report is not None:
        metrics["pdf_bytes_before"] = pdf_reduce_report.bytes_before
        metrics["pdf_bytes_after"] = pdf_reduce_report.bytes_after
        metrics["pdf_reduced_applied"] = pdf_reduce_report.applied

    return ProcessingResult(
        output_path=str(output_path),
        entities=entities,
        # Solo los tokens que ESTA ejecución enmascaró. `by_token` es el mapa acumulado de la sesión: debe serlo
        # para que los números de token sigan estables entre re-ejecuciones. Reportarlo completo
        # hacía parecer presente un token sin enmascarar: su información emergente seguía mencionando una aparición, y la
        # vista previa listaba un token sin ningún lugar en el documento.
        token_mapping_summary={
            token: list(surfaces)
            for token, surfaces in session.mapping.by_token.items()
            if token in set(mapping.values())
        },
        token_occurrence_counts={
            token: dict(counts) for token, counts in session.mapping.occurrence_counts.items()
        },
        entity_tokens=[mapping[entity] for entity in entities],
        pdf_reduce_report=pdf_reduce_report,
        warnings=parsed.warnings,
        metrics=metrics,
    )
