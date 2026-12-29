# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Modelos Pydantic del núcleo para el pipeline de yoltech.

Estos tipos forman la superficie pública entre analizadores (parsers), detectores,
el gestor de tokens y los escritores. Están diseñados para ser claros y concisos.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TokenType(StrEnum):
    """Categoría de token para entidades detectadas."""

    PERSON = "Person"
    COMPANY = "Company"
    ADDRESS = "ADDRESS"
    DATE = "DATE"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    NUMBER = "NUMBER"
    AMOUNT = "AMOUNT"
    DATA = "DATA"
    CRYPTO = "CRYPTO"

    @property
    def label(self) -> str:
        _SPANISH_LABELS = {
            "Person": "PERSONA",
            "PERSON": "PERSONA",
            "Company": "EMPRESA",
            "COMPANY": "EMPRESA",
            "ADDRESS": "DIRECCION",
            "DATE": "FECHA",
            "EMAIL": "CORREO",
            "PHONE": "TELEFONO",
            "NUMBER": "NUMERO",
            "AMOUNT": "MONTO",
            "DATA": "DATO",
            "CRYPTO": "CRIPTO",
        }
        return _SPANISH_LABELS.get(self.value, _SPANISH_LABELS.get(self.name, self.value))


class Run(BaseModel):
    """Registro contable para un fragmento de ejecución (run) dentro de un párrafo.

    ``text_start`` / ``text_end`` son desplazamientos de caracteres en el campo ``text``
    del :class:`TextBlock` padre. Permiten al escritor ubicar a qué fragmentos pertenece
    un tramo de detección sin reordenar el XML.
    """

    model_config = ConfigDict(frozen=True)

    run_id: int
    text_start: int
    text_end: int
    bbox: tuple[float, float, float, float] | None = None
    page: int | None = None
    font_name: str | None = None
    font_size: float | None = None
    font_flags: int | None = None
    char_widths: tuple[float, ...] | None = None


class TextSpan(BaseModel):
    """Rango de caracteres semiabierto [start, end) dentro de un TextBlock."""

    model_config = ConfigDict(frozen=True)

    block_id: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    bbox: tuple[float, float, float, float] | None = None
    page: int | None = None

    @model_validator(mode="after")
    def _check_order(self) -> TextSpan:
        if self.end <= self.start:
            raise ValueError(f"end ({self.end}) must be > start ({self.start})")
        return self

    @property
    def length(self) -> int:
        return self.end - self.start


class TableCellRef(BaseModel):
    """Coordenadas estructurales de un bloque de texto dentro de una cuadrícula de tabla."""

    model_config = ConfigDict(frozen=True)

    table_id: str
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    row_count: int = Field(gt=0)
    col_count: int = Field(gt=0)


class TextBlock(BaseModel):
    """Bloque de texto lógico (párrafo) con apuntador a sus ejecuciones correspondientes."""

    block_id: str
    text: str
    runs: list[Run] = Field(default_factory=list)
    table: TableCellRef | None = None


class HtmlSourceFragment(BaseModel):
    """Asigne una porción de un bloque de texto HTML a un valor de texto/cola/atributo DOM."""

    model_config = ConfigDict(frozen=True)

    element_path: tuple[int, ...]
    slot: Literal["text", "tail", "attr"]
    text_start: int = Field(ge=0)
    text_end: int = Field(ge=0)
    value_start: int = Field(ge=0)
    value_end: int = Field(ge=0)
    attr_name: str | None = None

    @model_validator(mode="after")
    def _check_fragment(self) -> HtmlSourceFragment:
        if self.text_end < self.text_start:
            raise ValueError("text_end must be greater than or equal to text_start")
        if self.value_end < self.value_start:
            raise ValueError("value_end must be greater than or equal to value_start")
        if self.slot == "attr" and not self.attr_name:
            raise ValueError("attr_name is required for attr fragments")
        if self.slot != "attr" and self.attr_name is not None:
            raise ValueError("attr_name is only valid for attr fragments")
        return self


class HtmlBlockMap(BaseModel):
    """Mapa de compensación para un bloque HTML."""

    fragments: list[HtmlSourceFragment] = Field(default_factory=list)


class Entity(BaseModel):
    """Una entidad detectada (o afirmada manualmente)."""

    model_config = ConfigDict(frozen=True)

    type: TokenType
    text: str
    span: TextSpan
    detector: str
    language: str | None = None
    normalized_text: str | None = None
    confidence: float = 1.0


class Warning_(BaseModel):
    """Una nota no fatal adjunta a un ParsedDocument o ProcessingResult."""

    model_config = ConfigDict(populate_by_name=True)

    code: str
    message: str
    tier: Literal["informational", "risky", "unsafe"] = "informational"


class ParsedDocument(BaseModel):
    """Salida de un analizador."""

    format: Literal["docx", "xlsx", "pdf", "txt", "md", "csv", "html", "rtf"]
    text_blocks: list[TextBlock]
    warnings: list[Warning_] = Field(default_factory=list)
    language_hint: str | None = None
    source_encoding: Literal["utf-8", "utf-8-sig", "cp1251"] | None = None
    line_endings: tuple[str, ...] = Field(default_factory=tuple)
    html_offset_map: dict[str, HtmlBlockMap] = Field(default_factory=dict)


class CustomMaskConfig(BaseModel):
    """Configuración efímera de datos que la persona usuaria desea ocultar."""

    model_config = ConfigDict(validate_assignment=True)

    enabled: bool = False
    mode: Literal["automatic", "custom", "combined"] = "automatic"
    entries: list[str] = Field(default_factory=list)
    ignore_case: bool = True
    ignore_accents: bool = True
    normalize_spaces: bool = True
    allow_line_breaks: bool = True
    whole_words: bool = False

    @model_validator(mode="after")
    def _validate_entries(self) -> "CustomMaskConfig":
        cleaned = [entry.strip() for entry in self.entries if entry.strip()]
        if len(cleaned) > 1000:
            raise ValueError("No se pueden configurar más de 1000 datos personalizados")
        if any(len(entry) > 256 for entry in cleaned):
            raise ValueError("Cada dato personalizado puede tener como máximo 256 caracteres")
        if sum(len(entry) for entry in cleaned) > 100_000:
            raise ValueError("La lista de datos personalizados es demasiado extensa")
        # Evita disparar validate_assignment desde el propio validador y provocar
        # recursión infinita durante la construcción de YoltechConfig.
        object.__setattr__(self, "entries", cleaned)
        return self


class PdfImageReduceSettings(BaseModel):
    """Ajustes de remuestreo y compresión para imágenes a color o en escala de grises."""

    downsample: bool = True
    target_ppi: float = Field(default=300.0, ge=9.0, le=2400.0)
    above_ppi: float = Field(default=450.0, ge=9.0, le=2400.0)
    compression: Literal["jpeg", "jpeg_only", "flate", "retain"] = "jpeg_only"
    jpeg_quality: int = Field(default=85, ge=1, le=100)

    @model_validator(mode="after")
    def _check_ppi_order(self) -> PdfImageReduceSettings:
        if self.above_ppi < self.target_ppi:
            raise ValueError(
                f"El umbral above_ppi ({self.above_ppi}) debe ser mayor o igual que target_ppi ({self.target_ppi})"
            )
        return self


class PdfMonoReduceSettings(BaseModel):
    """Ajustes de remuestreo y compresión para imágenes monocromas (1 bit / blanco y negro)."""

    downsample: bool = False
    target_ppi: float = Field(default=300.0, ge=9.0, le=2400.0)
    above_ppi: float = Field(default=450.0, ge=9.0, le=2400.0)
    compression: Literal["ccitt_g4", "flate", "retain"] = "retain"

    @model_validator(mode="after")
    def _check_ppi_order(self) -> PdfMonoReduceSettings:
        if self.above_ppi < self.target_ppi:
            raise ValueError(
                f"El umbral above_ppi ({self.above_ppi}) debe ser mayor o igual que target_ppi ({self.target_ppi})"
            )
        return self


class PdfReduceConfig(BaseModel):
    """Configuración de reducción y optimización post-testado para archivos PDF."""

    enabled: bool = True
    profile: Literal["screen", "print", "custom"] = "print"
    merge_fragments: bool = False
    color: PdfImageReduceSettings = Field(default_factory=PdfImageReduceSettings)
    gray: PdfImageReduceSettings = Field(default_factory=PdfImageReduceSettings)
    mono: PdfMonoReduceSettings = Field(default_factory=PdfMonoReduceSettings)
    discard_thumbnails: bool = True
    discard_alternate_images: bool = False
    discard_tags: bool = False
    discard_search_index: bool = False
    discard_print_settings: bool = False
    discard_form_actions: bool = False
    discard_metadata: bool = False
    flate_unencoded: bool = True
    lzw_to_flate: bool = True
    remove_invalid_links: bool = True
    remove_unreferenced_dests: bool = True
    object_streams: bool = True
    only_keep_if_smaller: bool = True


class PdfReduceReport(BaseModel):
    """Resumen numérico (sin PII) del resultado de la reducción post-testado de un PDF."""

    applied: bool
    reason: str | None = None
    bytes_before: int = Field(ge=0)
    bytes_after: int = Field(ge=0)
    saved_bytes: int = 0
    saved_percent: float = 0.0
    fragments_merged: int = 0
    images_inspected: int = 0
    images_resampled: int = 0
    images_recompressed: int = 0
    images_skipped_budget: int = 0
    objects_cleaned: int = 0


class YoltechConfig(BaseModel):
    """Configuración de tuberías."""
    strict_mode: bool = False
    mask_countries: bool = False
    mask_amounts: bool = False
    mask_public_entities: bool = False
    # Solo PDF: cubrir con cuadro negro en lugar de escribir etiquetas. Otros formatos ignoran la bandera.
    pdf_black_box: bool = True
    pdf_reduce: PdfReduceConfig = Field(default_factory=PdfReduceConfig)
    custom_masks: CustomMaskConfig = Field(default_factory=CustomMaskConfig)


class TokenMapping(BaseModel):
    """Estado mutable mantenido por una sesión - ver §7."""
    by_key: dict[tuple, str] = Field(default_factory=dict)
    by_token: dict[str, list[str]] = Field(default_factory=dict)
    counters: dict[TokenType, int] = Field(default_factory=dict)
    # How many times each surface was actually masked, per token. `by_token` holds
    # Ortografías DISTINTAS: sus consumidores (la exportación de mapeo, `unmask_token`) quieren eso:
    # por lo que no puede responder "cuántas menciones" y la información sobre herramientas de la interfaz de usuario que promete
    # "Fuente · N menciones" mostró 1 para un nombre enmascarado cinco veces.
    occurrence_counts: dict[str, dict[str, int]] = Field(default_factory=dict)


class Session(BaseModel):
    """Session state — see §7."""

    id: str
    mapping: TokenMapping
    started_at: datetime
    last_activity_at: datetime
    config: YoltechConfig

    @classmethod
    def new(cls, config: YoltechConfig) -> Session:
        now = datetime.now(UTC)
        return cls(
            id=uuid4().hex,
            mapping=TokenMapping(),
            started_at=now,
            last_activity_at=now,
            config=config,
        )

    def reset(self) -> None:
        self.mapping = TokenMapping()
        self.last_activity_at = datetime.now(UTC)


def _merge_whitespace_variants(counts: Mapping[str, int]) -> list[tuple[str, int]]:
    """Suma los recuentos de ortografía que difieren solo en los espacios en blanco, manteniendo la primera etiqueta.

    Ordenado por conteo, luego por primera aparición: la persona que llama muestra esta lista y
    La información sobre herramientas cuyas filas saltan entre ejecuciones es peor que una estable.
    """
    merged: dict[str, tuple[str, int]] = {}
    for surface, count in counts.items():
        key = " ".join(surface.split())
        label, total = merged.get(key, (surface, 0))
        # Prefiere la ortografía que no incluye saltos de línea, de modo que la etiqueta se lea como una sola línea.
        # dondequiera que se muestre, no sólo en HTML.
        if label != key and surface == key:
            label = surface
        merged[key] = (label, total + count)
    return sorted(merged.values(), key=lambda pair: -pair[1])


class ProcessingResult(BaseModel):
    """Devuelto por :func:`yoltech.core.pipeline.process_document`."""

    output_path: str
    entities: list[Entity]
    token_mapping_summary: dict[str, list[str]]
    warnings: list[Warning_]
    metrics: dict[str, Any]
    # Por ficha, cuántas veces se enmascaró cada superficie. El valor predeterminado es vacío para que la persona que llama
    # que construye un resultado a mano sigue funcionando; `token_source_variants` luego retrocede
    # a contar la lista de superficies distintas, que es lo que hacía antes.
    token_occurrence_counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    # El token con el que se enmascaró cada entidad, alineado posicionalmente con "entidades". Lectura
    # en cambio, el texto fuera de la superficie es incorrecto siempre que una ortografía lleva dos fichas:
    # una máscara manual escrita "Personalizada" al lado de la "Dirección" del detector, y luego la vista previa
    # etiquetó cada lugar con el primero de ellos, mostrando una ficha que el archivo no contiene.
    entity_tokens: list[str] = Field(default_factory=list)
    pdf_reduce_report: PdfReduceReport | None = None

    def token_source_variants(self, token_name: str) -> list[tuple[str, int]]:
        """Devuelve formas de superficie y sus recuentos para un nombre de token simple determinado.

        ``token_name`` es el nombre simple sin corchetes, p.e. ``"CORREO ELECTRÓNICO_1"``.
        Los recuentos provienen de ``token_occurrence_counts``: cuántas veces se escribe cada palabra.
        ENMASCARADO. `token_mapping_summary` no puede responder a eso: deduplica, porque su
        otros consumidores quieren la ortografía distinta, por lo que se informa un nombre enmascarado cinco veces
        una mención en una información sobre herramientas que dice "N menciones". Vuelve a contar esa lista.
        cuando los recuentos están ausentes (un resultado creado a mano) y devuelve ``[]`` para un
        ficha desconocida.

        Las ortografías que difieren sólo en espacios en blanco se informan como UNA variante, con su
        recuentos resumidos y la primera ortografía como etiqueta. Un documento envuelve una dirección.
        a través de una línea, por lo que la misma dirección con un salto de línea dentro y sin uno son
        superficies diferentes, pero HTML representa la ruptura como un espacio y la información sobre herramientas aparece
        dos filas que se leen idénticamente, una aparición cada una.
        """
        bracketed = f"[{token_name}]"
        counts = self.token_occurrence_counts.get(bracketed)
        if counts:
            return _merge_whitespace_variants(counts)
        surfaces = self.token_mapping_summary.get(bracketed)
        if not surfaces:
            return []
        return _merge_whitespace_variants(Counter(surfaces))

    def blocks_download(self, *, strict: bool) -> bool:
        for warning in self.warnings:
            if warning.tier == "unsafe":
                return True
            if strict and warning.tier == "risky":
                return True
        return False
