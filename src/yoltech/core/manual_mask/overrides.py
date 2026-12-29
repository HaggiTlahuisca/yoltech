# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""ManualOverride - user asserted entity locations (§4, §20)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from yoltech.core.models import TokenType

if TYPE_CHECKING:
    from yoltech.core.models import ParsedDocument


class DocxAnchor(BaseModel):
    """Coordenadas de párrafo/ejecución DOCX para un rango de texto seleccionado."""

    model_config = ConfigDict(frozen=True)

    paragraph_id: int = Field(ge=0)
    run_id: int = Field(ge=0)
    char_offset_start: int = Field(ge=0)
    char_offset_end: int = Field(ge=0)
    block_id: str | None = None

    @model_validator(mode="after")
    def _check_order(self) -> DocxAnchor:
        if self.char_offset_end <= self.char_offset_start:
            raise ValueError("char_offset_end must be greater than char_offset_start")
        return self


class PdfAnchor(BaseModel):
    """Coordenadas de página PDF/cuadro delimitador para redacción directa."""

    model_config = ConfigDict(frozen=True)

    page: int = Field(ge=0)
    bbox: tuple[float, float, float, float]
    block_id: str | None = None
    char_offset_start: int | None = Field(default=None, ge=0)
    char_offset_end: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_offsets(self) -> PdfAnchor:
        has_start = self.char_offset_start is not None
        has_end = self.char_offset_end is not None
        if has_start != has_end:
            raise ValueError("char_offset_start and char_offset_end must be provided together")
        if (
            self.char_offset_start is not None
            and self.char_offset_end is not None
            and self.char_offset_end <= self.char_offset_start
        ):
            raise ValueError("char_offset_end must be greater than char_offset_start")
        return self


class XlsxAnchor(BaseModel):
    """Coordenadas de celda XLSX más rango de texto seleccionado en la celda."""

    model_config = ConfigDict(frozen=True)

    sheet: str
    row: int = Field(ge=1)
    col: int = Field(ge=1)
    char_offset_start: int = Field(ge=0)
    char_offset_end: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_order(self) -> XlsxAnchor:
        if self.char_offset_end <= self.char_offset_start:
            raise ValueError("char_offset_end must be greater than char_offset_start")
        return self


class TextAnchor(BaseModel):
    """Coordenadas de bloque para máscaras manuales txt/md/csv/html/rtf."""

    model_config = ConfigDict(frozen=True)

    block_id: str
    char_offset_start: int = Field(ge=0)
    char_offset_end: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_order(self) -> TextAnchor:
        if self.char_offset_end <= self.char_offset_start:
            raise ValueError("char_offset_end must be greater than char_offset_start")
        return self


class ManualOverride(BaseModel):
    """Aserción de entidad proporcionada por el usuario con exactamente un ancla de formato."""

    model_config = ConfigDict(frozen=True)

    format: Literal["docx", "pdf", "xlsx", "txt", "md", "csv", "html", "rtf"]
    token_type: TokenType
    selected_text: str = Field(min_length=1)
    docx_anchor: DocxAnchor | None = None
    pdf_anchor: PdfAnchor | None = None
    xlsx_anchor: XlsxAnchor | None = None
    text_anchor: TextAnchor | None = None

    @model_validator(mode="after")
    def _exactly_one_anchor(self) -> ManualOverride:
        anchors = [self.docx_anchor, self.pdf_anchor, self.xlsx_anchor, self.text_anchor]
        populated = sum(1 for anchor in anchors if anchor is not None)
        if populated != 1:
            raise ValueError(f"exactly one anchor must be populated, got {populated}")

        expected_field = (
            "text_anchor"
            if self.format in {"txt", "md", "csv", "html", "rtf"}
            else f"{self.format}_anchor"
        )
        if getattr(self, expected_field) is None:
            raise ValueError(f"{expected_field} must be populated for format={self.format!r}")
        return self

    @classmethod
    def from_pane_offset(
        cls,
        parsed: ParsedDocument,
        start: int,
        end: int,
        token_type: str,
    ) -> ManualOverride:
        """Convierta el desplazamiento de caracteres absoluto del panel en una anulación manual.

        El panel de vista previa muestra todos los bloques de texto concatenados con un solo
        separador de nueva línea entre ellos (desplazamiento +1 por límite de bloque).  nosotros
        Camine por los bloques para encontrar cuál contiene *inicio*, calcule el
        inicio/fin relativo al bloque, extraiga el texto seleccionado y luego cree el
        ancla de formato apropiado.
        """
        cursor = 0
        for block in parsed.text_blocks:
            block_len = len(block.text)
            if start < cursor + block_len:
                rel_start = start - cursor
                rel_end = min(end - cursor, block_len)
                return cls.from_block_offset(
                    parsed,
                    block_id=block.block_id,
                    start=rel_start,
                    end=rel_end,
                    token_type=token_type,
                )
            cursor += block_len + 1  # +1 para separador de nueva línea entre bloques

        raise ValueError(f"offset {start} out of pane range (total len {cursor})")

    @classmethod
    def from_block_offset(
        cls,
        parsed: ParsedDocument,
        block_id: str,
        start: int,
        end: int,
        token_type: str,
    ) -> ManualOverride:
        """Convierta una selección de IU relativa al bloque en una Anulación manual."""
        block_by_id = {block.block_id: block for block in parsed.text_blocks}
        block = block_by_id.get(block_id)
        if block is None:
            raise ValueError(f"unknown block_id {block_id!r}")
        if start < 0 or end > len(block.text) or end <= start:
            raise ValueError(f"invalid selection [{start},{end}) for block {block_id!r}")

        selected = block.text[start:end]
        if not selected:
            raise ValueError(f"selection [{start},{end}) maps to empty text in block {block_id!r}")

        token_type_enum = _coerce_token_type(token_type)
        if parsed.format == "docx":
            anchor = DocxAnchor(
                paragraph_id=_docx_paragraph_id(block_id),
                run_id=0,
                char_offset_start=start,
                char_offset_end=end,
                block_id=block_id,
            )
            return cls(
                format="docx",
                token_type=token_type_enum,
                selected_text=selected,
                docx_anchor=anchor,
            )
        if parsed.format == "xlsx":
            sheet, row, col = _parse_xlsx_block_id(block_id)
            anchor_xl = XlsxAnchor(
                sheet=sheet,
                row=row,
                col=col,
                char_offset_start=start,
                char_offset_end=end,
            )
            return cls(
                format="xlsx",
                token_type=token_type_enum,
                selected_text=selected,
                xlsx_anchor=anchor_xl,
            )
        if parsed.format == "pdf":
            selected_runs = [
                run
                for run in block.runs
                if run.bbox is not None and run.text_start < end and start < run.text_end
            ]
            bbox = _union_bboxes([run.bbox for run in selected_runs if run.bbox is not None])
            if bbox is None:
                run = block.runs[0] if block.runs else None
                bbox = run.bbox if run and run.bbox else (0.0, 0.0, 0.0, 0.0)
            page = next(
                (run.page for run in selected_runs if run.page is not None),
                block.runs[0].page if block.runs and block.runs[0].page is not None else 0,
            )
            anchor_pdf = PdfAnchor(
                page=page,
                bbox=bbox,
                block_id=block_id,
                char_offset_start=start,
                char_offset_end=end,
            )
            return cls(
                format="pdf",
                token_type=token_type_enum,
                selected_text=selected,
                pdf_anchor=anchor_pdf,
            )
        if parsed.format in {"txt", "md", "csv", "html", "rtf"}:
            return cls(
                format=parsed.format,
                token_type=token_type_enum,
                selected_text=selected,
                text_anchor=TextAnchor(
                    block_id=block_id,
                    char_offset_start=start,
                    char_offset_end=end,
                ),
            )
        raise ValueError(f"formato no compatible {parsed.format!r}")


def _coerce_token_type(token_type: str) -> TokenType:
    raw = token_type.strip()
    for value in TokenType:
        if raw == value.value or raw.upper() == value.name or raw.upper() == value.value.upper():
            return value
    aliases = {
        "EMAIL": TokenType.EMAIL,
        "CORREO": TokenType.EMAIL,
        "PHONE": TokenType.PHONE,
        "TELEFONO": TokenType.PHONE,
        "TELÉFONO": TokenType.PHONE,
        "ADDRESS": TokenType.ADDRESS,
        "DIRECCION": TokenType.ADDRESS,
        "DIRECCIÓN": TokenType.ADDRESS,
        "DATE": TokenType.DATE,
        "FECHA": TokenType.DATE,
        "PERSON": TokenType.PERSON,
        "PERSONA": TokenType.PERSON,
        "COMPANY": TokenType.COMPANY,
        "EMPRESA": TokenType.COMPANY,
        "DOCNUMBER": TokenType.NUMBER,
        "DOCUMENT": TokenType.NUMBER,
        "PASSPORT": TokenType.NUMBER,
        "NUMBER": TokenType.NUMBER,
        "NUMERO": TokenType.NUMBER,
        "NÚMERO": TokenType.NUMBER,
        "AMOUNT": TokenType.AMOUNT,
        "MONTO": TokenType.AMOUNT,
        "CUSTOM": TokenType.DATA,
        "DATA": TokenType.DATA,
        "DATO": TokenType.DATA,
        "CRYPTO": TokenType.CRYPTO,
        "CRIPTO": TokenType.CRYPTO,
        "RFC": TokenType.NUMBER,
        "CURP": TokenType.DATA,
        "OFICIO": TokenType.NUMBER,
        "EXPEDIENTE": TokenType.NUMBER,
        "REFERENCIA": TokenType.NUMBER,
        "TARJETA": TokenType.NUMBER,
        "CLABE": TokenType.NUMBER,
    }
    return aliases.get(raw.replace(" ", "").replace("_", "").upper(), TokenType.DATA)


def _docx_paragraph_id(block_id: str) -> int:
    try:
        return int(block_id.rsplit("p_", 1)[1].split("|", 1)[0])
    except (IndexError, ValueError) as exc:
        raise ValueError(f"invalid docx block id {block_id!r}") from exc


def override_span(override: ManualOverride) -> tuple[str, int, int] | None:
    """El bloque coordina un punto de anulación existente en, o Ninguno cuando no tiene ninguno.

    Permite que la persona que llama distinga un lugar ya enmascarado de uno nuevo. Cada ancla lleva
    compensaciones relativas al bloque; sólo el ancla de PDF puede omitirlos (una máscara de solo bbox
    anterior al apoyo de compensación), y entonces el lugar no es comparable.
    """
    if override.text_anchor is not None:
        anchor = override.text_anchor
        return (anchor.block_id, anchor.char_offset_start, anchor.char_offset_end)
    if override.docx_anchor is not None and override.docx_anchor.block_id is not None:
        docx = override.docx_anchor
        assert docx.block_id is not None
        return (docx.block_id, docx.char_offset_start, docx.char_offset_end)
    if override.xlsx_anchor is not None:
        xlsx = override.xlsx_anchor
        block_id = f"xlsx/{xlsx.sheet}/{xlsx.row}/{xlsx.col}"
        return (block_id, xlsx.char_offset_start, xlsx.char_offset_end)
    if override.pdf_anchor is not None:
        pdf = override.pdf_anchor
        if pdf.block_id is None or pdf.char_offset_start is None or pdf.char_offset_end is None:
            return None
        return (pdf.block_id, pdf.char_offset_start, pdf.char_offset_end)
    return None


def _parse_xlsx_block_id(block_id: str) -> tuple[str, int, int]:
    try:
        prefix, sheet, row, col = block_id.split("/", 3)
        if prefix != "xlsx":
            raise ValueError
        return sheet, int(row), int(col)
    except ValueError as exc:
        raise ValueError(f"identificador de bloque XLSX no válido {block_id!r}") from exc


def _union_bboxes(
    bboxes: list[tuple[float, float, float, float]],
) -> tuple[float, float, float, float] | None:
    if not bboxes:
        return None
    x0 = min(bbox[0] for bbox in bboxes)
    y0 = min(bbox[1] for bbox in bboxes)
    x1 = max(bbox[2] for bbox in bboxes)
    y1 = max(bbox[3] for bbox in bboxes)
    return (x0, y0, x1, y1)
