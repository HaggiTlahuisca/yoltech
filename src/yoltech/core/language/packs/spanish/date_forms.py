# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Formas de FECHA en español y supresión de nombres de calle para el DateDetector compartido.

Se movió desde ``core.detection.regex_detectors.date_detector`` (plan 004) para que el
detector compartido siga siendo independiente del idioma. El paquete español expone
:data:`SPANISH_DATE_EXTENSION` mediante su atributo ``date_extension``; el detector la
toma del registro, agrega ``extra_date_patterns`` a su alternancia y llama a ``suppress``
en cada coincidencia.

Historial: los patrones y la heurística de nombres de calle llegaron con los PR #104/#106
(Q-028 #9 / #1). Los comentarios se conservan literalmente porque registran el razonamiento
de cada rama.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_MONTH_ES_FULL = (
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    r"septiembre|setiembre|octubre|noviembre|diciembre"
)
# Las abreviaturas chocan con palabras comunes ("ago" es un adverbio en inglés, "mar" una
# abreviatura de mes en inglés), por eso la forma abreviada REQUIERE el marco completo
# ``D <mes> AAAA`` (día antes, año después).
_MONTH_ES_ABBR = r"ene|feb|mar|abr|may|jun|jul|ago|sept|sep|oct|nov|dic"

# Formas extensas y abreviadas en español (Q-028 #9). dateparser solo se ejecuta con
# ru/en, así que sin estas el detector solo capturaba el fragmento del año de
# "15 de julio de 2025", lo que afectaba la precisión en documentos en español.
#
# Se agregan como ramas extra de alternancia a la expresión regular de fecha del detector
# compartido, sin distinguir mayúsculas (orden conservado del _DATE_RE original):
#   * 15 de julio de 2025 / 15 julio 2025 / 15 de julio
#   * 01 ago 2025 / 05 sep 2025: día y año son obligatorios (ver nota arriba)
#   * Agosto 2025 / agosto de 2025: etiquetas de periodo y encabezados de columna
#   * dic. 2026 / may 2026: etiqueta abreviada de periodo, sin día (ver abajo)
_EXTRA_DATE_PATTERNS: tuple[str, ...] = (
    rf"\b\d{{1,2}}\s+(?:de\s+)?(?:{_MONTH_ES_FULL})(?:\s+(?:de\s+)?\d{{4}})?\b",
    rf"\b\d{{1,2}}\s+(?:{_MONTH_ES_ABBR})\.?\s+\d{{4}}\b",
    rf"\b(?:{_MONTH_ES_FULL})\s+(?:de\s+)?\d{{4}}\b",
    # Day-less abbreviated label ("Vigente desde mar. 2026 hasta dic. 2026").
    # The day-bearing branch above cannot reach it, and dateparser runs with
    # ru/en so it does not know "dic"/"ene" at all — the whole date leaked, only
    # the bare year surviving. Safe without the day frame because the year is
    # mandatory AND restricted to a plausible century.
    #
    # Global rather than hint-scoped, unlike the Italian twin of this pattern:
    # every Spanish abbreviation that is also an ordinary English word ("mar",
    # "may", "sep", "oct", "nov") is ALSO an English month abbreviation, so the
    # shared baseline claims those spans on an English document whether this
    # pattern runs or not — scoping would forfeit "ene 2026"/"dic 2026" on
    # mixed-language documents and prevent nothing. Italian "set"/"gen"/"mag"
    # are in no English month list, which is why that pack scopes its copy.
    rf"\b(?:{_MONTH_ES_ABBR})\.?\s+(?:19|20)\d{{2}}\b",
)

# Range connectives Spanish uses between the two ends of a date range. The
# shared detector carries only its baseline English set, so "de mar hasta jun"
# needs "hasta" declared here (see ``DateLanguageExtension.range_connectors``).
# "al"/"hasta el" are deliberately absent: "salida al mar", "acceso al mar" are
# idiomatic, and a grammatical Spanish range with an article takes a DAY after it
# ("hasta el 15 de junio"), which is a day-led endpoint the shared range rule
# rejects anyway — so they would add idiom risk and no reach.
_RANGE_CONNECTORS: tuple[str, ...] = ("a", "hasta")

# Prepositions of means / place. Standing directly before a guarded abbreviation
# they show it is the sea rather than March: "el transporte se realizará por mar
# hasta junio de 2026" is cargo travelling BY SEA until June, and reading it as a
# range re-admitted the very false positive this work removes. A real range either
# carries no preposition ("Reporte de mar a jun" carries the opener "de", which is
# deliberately absent here) or none at all, so listing these cannot cost a range.
_RANGE_BLOCKING_PREFIXES: tuple[str, ...] = ("por", "vía", "via")

# Mexican streets are routinely named after dates ("Calle 5 de Mayo",
# "Av. 16 de Septiembre"). A YEARLESS ``D de <mes>`` match is suppressed when
# a street-type word precedes it or a house number follows it — DATE outranks
# address_ner in conflict resolution, so a stray date span would carve the
# street name out of the address and leave the rest unmasked.
_ES_YEARLESS_DATE_RE = re.compile(
    rf"\d{{1,2}}\s+(?:de\s+)?(?:{_MONTH_ES_FULL})",
    re.IGNORECASE,
)
_ES_STREET_PREFIX_RE = re.compile(
    r"(?:\bcalle|\bav(?:enida)?\.?|\bcalz(?:ada)?\.?|\bblvd\.?|\bboulevard|"
    r"\bpaseo|\bcarretera|\bcamino|\bprivada|\bandador|\beje)\s*$",
    re.IGNORECASE,
)
_ES_HOUSE_NUMBER_RE = re.compile(
    r"^\s+(?:n[o°º]\.?\s*)?\d{1,4}\b(?!\s*de\b)|^\s+s/n\b",
    re.IGNORECASE,
)
# "D de <mes> NNNN" with a bare numeric tail (no "de" before it) — used to
# tell an implausible-year house number ("5 de Mayo 1500") from a real date
# ("5 de mayo 2025"); a "de YYYY" tail is always a date and never matches.
_ES_DATE_NUMERIC_TAIL_RE = re.compile(
    rf"\d{{1,2}}\s+(?:de\s+)?(?:{_MONTH_ES_FULL})\s+(\d{{4}})",
    re.IGNORECASE,
)


def is_street_name_date(raw: str, text: str, start: int, end: int) -> bool:
    if not _ES_YEARLESS_DATE_RE.match(raw):
        return False
    left = text[max(0, start - 24) : start]
    # A street-type word right before the match wins outright: in
    # "Avenida 20 de Noviembre 1500" the trailing 4-digit run is a house
    # number that the optional-year branch greedily swallowed, not a year.
    if _ES_STREET_PREFIX_RE.search(left):
        return True
    # No street word, but the optional-year branch swallowed a 4-digit tail
    # that is not a plausible legal-document year ("5 de Mayo 1500, Centro"):
    # an implausible bare tail (no "de" before it) is a house number.
    tail = _ES_DATE_NUMERIC_TAIL_RE.fullmatch(raw)
    if tail is not None:
        return not tail.group(1).startswith(("19", "20"))
    # Without a street word, only the yearless form is suppressible — and only
    # when a house number follows ("5 de Mayo 123"); a real year keeps the date.
    if not _ES_YEARLESS_DATE_RE.fullmatch(raw):
        return False
    right = text[end : end + 12]
    return bool(_ES_HOUSE_NUMBER_RE.match(right))


# Fecha de publicación en un diario oficial o gaceta ("publicado en el Diario Oficial de la
# Federación el 12 de marzo de 2024", "DOF 12/03/2024"). La fecha no identifica a nadie y su
# enmascarado vuelve ilegible el documento legal citado. Se busca solo en la misma cláusula:
# la palabra clave debe aparecer antes de la fecha sin un punto, punto y coma o salto de línea.
_ES_PUBLICATION_CONTEXT_RE = re.compile(
    r"(?i)(?:diario\s+oficial(?:\s+de\s+la\s+federaci[oó]n)?|\bDOF\b|gaceta\s+(?:oficial)?)"
    r"[^.;\n]{0,40}$"
)

# Referencia a una ley, código, reglamento o decreto cuya fecha de expedición se cita
# ("Ley Federal de Protección de Datos Personales en Posesión de los Particulares, de 5 de julio
# de 2010"). Solo se suprime cuando la fecha sigue de inmediato al conector "de" de la norma.
_ES_LAW_REFERENCE_CONTEXT_RE = re.compile(
    r"(?i)\b(?:ley|c[oó]digo|reglamento|decreto|estatuto)\b[^.;\n]{0,80}\bde\s*$"
)

# En resoluciones y jurisprudencia son periodos o referencias bibliográficas,
# no fechas personales: "febrero de 2026" y el fragmento "de junio".
_ES_PERIOD_MONTH_YEAR_RE = re.compile(
    rf"^(?:{_MONTH_ES_FULL})\s+(?:de\s+)?(?:19|20)\d{{2}}$",
    re.IGNORECASE,
)
_ES_BARE_MONTH_FRAGMENT_RE = re.compile(
    rf"^de\s+(?:{_MONTH_ES_FULL})$",
    re.IGNORECASE,
)


def is_publication_or_law_date(raw: str, text: str, start: int, end: int) -> bool:
    """Verdadero cuando la fecha es de publicación en diario oficial o cita la expedición de una norma.

    Solo se mira la cláusula que precede a la fecha (sin punto, punto y coma ni salto de línea
    de por medio), para no suprimir fechas de otras oraciones.
    """
    left = text[max(0, start - 120) : start]
    clause = re.split(r"[.;\n]", left)[-1]
    if _ES_PUBLICATION_CONTEXT_RE.search(clause):
        return True
    return bool(_ES_LAW_REFERENCE_CONTEXT_RE.search(clause))


@dataclass(frozen=True)
class _SpanishDateExtension:
    """Spanish ``DateLanguageExtension`` implementation (see protocol docstring)."""

    extra_date_patterns: tuple[str, ...] = _EXTRA_DATE_PATTERNS
    # Empty on purpose: see the note on the day-less pattern above for why every
    # Spanish shape here is safe to run globally.
    hint_scoped_date_patterns: tuple[str, ...] = ()
    parse_languages: tuple[str, ...] = ("es",)
    range_connectors: tuple[str, ...] = _RANGE_CONNECTORS
    range_blocking_prefixes: tuple[str, ...] = _RANGE_BLOCKING_PREFIXES

    def suppress(self, raw: str, text: str, start: int, end: int) -> bool:
        normalized = raw.strip(" \t\n\r.,;:()[]{}\"'")
        return (
            is_street_name_date(raw, text, start, end)
            or is_publication_or_law_date(raw, text, start, end)
            or bool(_ES_PERIOD_MONTH_YEAR_RE.fullmatch(normalized))
            or bool(_ES_BARE_MONTH_FRAGMENT_RE.fullmatch(normalized))
        )


SPANISH_DATE_EXTENSION = _SpanishDateExtension()
