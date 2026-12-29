# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""XlsxParser — see tech-spec §5."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

import openpyxl
from openpyxl.cell.cell import Cell
from openpyxl.styles.numbers import is_datetime
from openpyxl.utils.exceptions import InvalidFileException

from yoltech.core.errors import ParseError
from yoltech.core.models import ParsedDocument, TableCellRef, TextBlock


class XlsxParser:
    """Extracts text-bearing worksheet cells into pipeline TextBlocks."""

    def parse(self, path: Path) -> ParsedDocument:
        try:
            wb = openpyxl.load_workbook(str(path), data_only=False)
        except (BadZipFile, InvalidFileException, OSError) as exc:
            raise ParseError(f"{path}: invalid xlsx ({exc})") from exc
        text_blocks: list[TextBlock] = []
        for ws in wb.worksheets:
            # ws.max_row / ws.max_column reflejan el rango utilizado; hojas vacias
            # informe 1x1 en openpyxl. Sujete a >=1 para que TableCellRef siga siendo válido
            # incluso cuando se omitieron todas las celdas de una hoja.
            row_count = max(ws.max_row or 0, 1)
            col_count = max(ws.max_column or 0, 1)
            sheet_table_id = f"xlsx/{ws.title}"
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is None or cell.data_type == "f":
                        continue
                    text_blocks.append(
                        TextBlock(
                            block_id=f"xlsx/{ws.title}/{cell.row}/{cell.column}",
                            text=self._cell_text(cell),
                            runs=[],
                            table=TableCellRef(
                                table_id=sheet_table_id,
                                row=cell.row - 1,
                                col=cell.column - 1,
                                row_count=row_count,
                                col_count=col_count,
                            ),
                        )
                    )
        return ParsedDocument(format="xlsx", text_blocks=text_blocks, warnings=[])

    @staticmethod
    def _cell_text(cell: Cell) -> str:
        value = cell.value
        if isinstance(value, datetime):
            datetime_format = is_datetime(cell.number_format)
            if datetime_format == "date":
                return value.date().isoformat()
            if datetime_format == "time":
                return value.time().isoformat()
        return str(value)
