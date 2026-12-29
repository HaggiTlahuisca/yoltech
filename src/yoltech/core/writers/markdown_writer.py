# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Conversión de DOCX anonimizado a Markdown.

El flujo es anonimizar primero el Word y luego convertirlo, para no partir
nombres ni marcadores a mitad de un run. Este módulo solo transforma el
contenido ya anonimizado; no detecta ni reemplaza nada por sí mismo.

Conserva encabezados (estilos Heading/Título), negritas y cursivas, listas
con viñetas o numeración, tablas (con <br> dentro de celdas) y notas al pie.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_list_formats(z: zipfile.ZipFile) -> dict[str, dict[str, str]]:
    """Devuelve numId -> {nivel: formato} desde numbering.xml (viñetas vs. números)."""
    if "word/numbering.xml" not in z.namelist():
        return {}
    root = ET.fromstring(z.read("word/numbering.xml"))
    abstract: dict[str, dict[str, str]] = {}
    for an in root.iter(W + "abstractNum"):
        levels: dict[str, str] = {}
        for lvl in an.iter(W + "lvl"):
            fmt = lvl.find(W + "numFmt")
            levels[lvl.get(W + "ilvl") or "0"] = (
                fmt.get(W + "val") if fmt is not None else "bullet"
            ) or "bullet"
        abstract[an.get(W + "abstractNumId") or ""] = levels
    result: dict[str, dict[str, str]] = {}
    for num in root.iter(W + "num"):
        ref = num.find(W + "abstractNumId")
        if ref is not None:
            result[num.get(W + "numId") or ""] = abstract.get(ref.get(W + "val") or "", {})
    return result


def _md_escape(text: str) -> str:
    # No se escapan [ ] ni _ para que los marcadores [PERSONA_1] se lean bien.
    return re.sub(r"([*`<>])", r"\\\1", text)


def _docx_runs_md(p: ET.Element) -> str:
    """Texto de un párrafo con negrita y cursiva, uniendo fragmentos con el mismo formato."""
    pieces: list[tuple[bool, bool, str]] = []
    for r in p.iter(W + "r"):
        rpr = r.find(W + "rPr")

        def on(tag: str, rpr: ET.Element | None = rpr) -> bool:
            el = rpr.find(W + tag) if rpr is not None else None
            return el is not None and el.get(W + "val") not in ("0", "false")

        bold, italic = on("b"), on("i")
        for child in r:
            if child.tag == W + "t":
                pieces.append((bold, italic, _md_escape(child.text or "")))
            elif child.tag == W + "tab":
                pieces.append((bold, italic, " "))
            elif child.tag in (W + "br", W + "cr"):
                pieces.append((False, False, "  \n"))
            elif child.tag == W + "footnoteReference":
                pieces.append((False, False, f"[^{child.get(W + 'id')}]"))

    merged: list[list] = []
    for bold, italic, text in pieces:
        if merged and merged[-1][0] == bold and merged[-1][1] == italic:
            merged[-1][2] += text
        else:
            merged.append([bold, italic, text])

    out: list[str] = []
    for bold, italic, text in merged:
        core = text.strip()
        if (bold or italic) and core:
            # Los espacios quedan fuera de las marcas para que Markdown las reconozca.
            mark = "***" if bold and italic else "**" if bold else "*"
            lead = text[: len(text) - len(text.lstrip())]
            trail = text[len(text.rstrip()) :]
            out.append(f"{lead}{mark}{core}{mark}{trail}")
        else:
            out.append(text)
    return "".join(out).strip()


def _docx_paragraph_md(p: ET.Element, lists: dict[str, dict[str, str]]) -> str:
    text = _docx_runs_md(p)
    ppr = p.find(W + "pPr")
    style = ""
    if ppr is not None and ppr.find(W + "pStyle") is not None:
        style = ppr.find(W + "pStyle").get(W + "val", "")  # type: ignore[union-attr]

    heading = re.match(r"(?i)(?:heading|t[ií]tulo|encabezado)\s*(\d)", style)
    if text and heading:
        return "#" * min(int(heading.group(1)), 6) + " " + text
    if text and re.fullmatch(r"(?i)title|t[ií]tulo", style):
        return "# " + text

    numpr = ppr.find(W + "numPr") if ppr is not None else None
    if text and numpr is not None:
        ilvl_el = numpr.find(W + "ilvl")
        numid_el = numpr.find(W + "numId")
        ilvl = (ilvl_el.get(W + "val") if ilvl_el is not None else None) or "0"
        numid = (numid_el.get(W + "val") if numid_el is not None else None) or ""
        fmt = lists.get(numid, {}).get(ilvl, "bullet")
        bullet = "-" if fmt in ("bullet", "none") else "1."
        return "    " * int(ilvl) + f"{bullet} {text}"
    return text


def _docx_table_md(tbl: ET.Element, lists: dict[str, dict[str, str]]) -> str:
    rows: list[list[str]] = []
    for tr in tbl.findall(W + "tr"):
        cells: list[str] = []
        for tc in tr.findall(W + "tc"):
            paras = [_docx_paragraph_md(p, lists) for p in tc.iter(W + "p")]
            cells.append("<br>".join(t for t in paras if t).replace("|", "\\|"))
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _docx_blocks_md(parent: ET.Element, lists: dict[str, dict[str, str]]) -> list[str]:
    blocks: list[str] = []
    for el in parent:
        if el.tag == W + "p":
            blocks.append(_docx_paragraph_md(el, lists))
        elif el.tag == W + "tbl":
            blocks.append(_docx_table_md(el, lists))
        elif el.tag in (W + "sdt", W + "sdtContent", W + "customXml", W + "ins"):
            blocks.extend(_docx_blocks_md(el, lists))
    return blocks


def docx_to_markdown(data: bytes) -> str:
    """Convierte los bytes de un .docx (ya anonimizado) en texto Markdown."""
    z = zipfile.ZipFile(BytesIO(data))
    lists = _docx_list_formats(z)
    body = ET.fromstring(z.read("word/document.xml")).find(W + "body")
    if body is None:
        return ""
    blocks = _docx_blocks_md(body, lists)

    # Los párrafos de lista seguidos van juntos; el resto se separa con línea en blanco.
    out: list[list] = []
    for block in blocks:
        if not block:
            continue
        is_item = re.match(r"\s*(?:-|1\.) ", block)
        if out and is_item and out[-1][1]:
            out[-1][0] += "\n" + block
        else:
            out.append([block, bool(is_item)])
    md = "\n\n".join(block for block, _ in out)

    if "word/footnotes.xml" in z.namelist():
        notes: list[str] = []
        for fn in ET.fromstring(z.read("word/footnotes.xml")).iter(W + "footnote"):
            fid = fn.get(W + "id")
            if fid and int(fid) > 0:
                text = " ".join(t for t in (_docx_runs_md(p) for p in fn.iter(W + "p")) if t)
                text = re.sub(r"^\[\^\d+\]\s*", "", text)
                notes.append(f"[^{fid}]: {text}")
        if notes:
            md += "\n\n" + "\n".join(notes)
    return md + "\n"
