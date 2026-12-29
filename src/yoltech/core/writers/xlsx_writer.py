# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""XlsxWriter — cell-level replacement for parsed worksheet blocks (§5)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import openpyxl
from openpyxl.cell.cell import Cell

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument


class XlsxWriter:
    """Writes token replacements into xlsx cells and strips cell comments."""

    output_suffix = ".xlsx"

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
    ) -> None:
        wb = openpyxl.load_workbook(str(input_path), data_only=False)
        text_by_block = {block.block_id: block.text for block in parsed.text_blocks}
        entities_by_block: dict[str, list[tuple[Entity, str]]] = defaultdict(list)
        for entity, token in mapping.items():
            entities_by_block[entity.span.block_id].append((entity, token))

        for block_id, items in entities_by_block.items():
            if not block_id.startswith("xlsx/"):
                continue
            sheet_name, row, column = self._parse_block_id(block_id)
            ws = wb[sheet_name]
            cell = ws.cell(row=row, column=column)
            if not isinstance(cell, Cell):
                raise WriteError(f"no se puede escribir en la celda combinada de XLSX del bloque {block_id!r}")
            try:
                value = text_by_block[block_id]
            except KeyError as exc:
                raise WriteError(f"falta el texto analizado de xlsx block {block_id!r}") from exc
            items.sort(key=lambda item: item[0].span.start, reverse=True)
            for entity, token in items:
                value = value[: entity.span.start] + token + value[entity.span.end :]
            cell.value = value

        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.comment is not None:
                        cell.comment = None
                    if cell.data_type == "f":
                        cell.value = None
                    if cell.hyperlink is not None:
                        cell.hyperlink = None

        try:
            wb.save(str(output_path))
        except OSError as exc:
            raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc

    @staticmethod
    def _parse_block_id(block_id: str) -> tuple[str, int, int]:
        try:
            _prefix, sheet_name, row, column = block_id.split("/", 3)
            return sheet_name, int(row), int(column)
        except ValueError as exc:
            raise WriteError(f"identificador de bloque XLSX no válido {block_id!r}") from exc
