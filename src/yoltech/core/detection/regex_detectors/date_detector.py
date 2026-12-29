# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de fechas, para español de México.

Estrategia
----------
* Un barrido con expresiones regulares captura las formas canónicas numéricas
  y de mes completo que la librería ``dateparser`` no extrae de forma fiable
  de texto corrido (en especial ``dd.mm.yyyy`` y ``Month D, YYYY``). Son las
  formas realistas que aparecen en documentos legales del MVP-0 y que se
  describen en los criterios de aceptación de Sprint 2, Task C15.
* ``dateparser.search.search_dates`` se ejecuta después para captar las formas
  en lenguaje natural en español (``1 julio 2024``,
  ``hoy``, etc.) que el barrido regex no cubre.
* Los tramos que se solapan con una coincidencia regex ya emitida se descartan
  para evitar doble etiquetado (dateparser a veces devuelve un fragmento como
  ``"2024"`` dentro de ``"01.01.2024"``).

"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from dateparser.search import search_dates

from yoltech.core.language.date_extension import DateLanguageExtension
from yoltech.core.language.packs.registry import default_registry
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

# Formas numéricas y de mes completo comunes en documentos legales en español (la base).
# Las formas propias de cada idioma (por ejemplo ``15 de julio de 2025`` o calles
# con nombre de fecha) NO se codifican aquí: llegan por el hook ``date_extension``
# de cada paquete de idioma (ver ``core.language.date_extension``), así que agregar
# un idioma nunca exige editar este detector.
#
# - ``\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b``   — 01.01.2024, 1/1/2024, 1.1.24
# - ``\b\d{4}-\d{2}-\d{2}\b``               — 2024-01-01 (ISO)
# Los nombres de mes en español llegan por la extensión del paquete mexicano.
_MONTH_EN_FULL = (
    r"January|February|March|April|May|June|July|August|September|"
    r"October|November|December"
)
_MONTH_EN_ABBR = r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
_MONTH_EN = f"{_MONTH_EN_FULL}|{_MONTH_EN_ABBR}"
# El punto final pertenece solo a una ABREVIATURA, y a nada más. Conviene dejarlo
# explícito: si el punto fuera opcional después de cada alternativa (incluidos los
# nombres completos) y la búsqueda no distinguiera mayúsculas, el fin normal de una
# oración calificaría como abreviatura y el tramo alcanzaría el número de la
# SIGUIENTE oración: "The protesters may march. 1 officer will supervise." producía
# "march. 1", y "The term ends in March. 1 copy will be filed." producía "March. 1",
# enmascarando un conteo sin relación junto con un mes real. Un nombre de mes
# completo nunca se abrevia, así que un punto después de él siempre es puntuación.
_MONTH_EN_DOTTED = f"(?:{_MONTH_EN_FULL})|(?:{_MONTH_EN_ABBR})\\.?"
_MONTH_YEAR_GROUP = "month_year"
_BASELINE_DATE_PATTERNS: tuple[str, ...] = (
    r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b",
    r"\b\d{4}-\d{2}-\d{2}\b",
    r"(?<![\w\-/])(?:0?[1-9]|[12]\d|3[01])-(?:0?[1-9]|1[0-2])-(?:19\d{2}|20\d{2}|\d{2})(?![\w\-/])",
)

# Una coincidencia de mes + año debe ceder ante la fecha completa cuando un DÍA la
# antecede: "15 March 2026", "15th March 2026", "on the 15th of March 2026". Reclamar
# "March 2026" ahí gana el solapamiento frente al tramo completo de dateparser y deja
# en el documento el número de día que identifica: una fuga de recall P0, no solo una
# máscara más corta. Los sufijos ordinales son la razón por la que no bastaba un par
# de lookbehind simple ``(?<!\d)(?<!\d\s)``: "15th " termina en letra. Se busca con
# ``pos`` y no sobre un recorte, para que ``\b`` siga viendo el carácter anterior a la
# ventana y un número largo ("123456 March 2026") no pueda simular un límite en el corte.
#
# El separador es una CLASE, no un espacio: "15, March 2026", "15th, March 2026",
# "15-March 2026" y "15/March 2026" separan todos un día de su mes, y probar solo
# espacios en blanco dejaba el día suelto igual que con los ordinales. Un punto
# suelto NO está en la clase a propósito: "15. March 2026" es la forma ordinal
# alemana del día, dateparser no ofrece para ella un tramo más completo (devuelve
# solo "March 2026"), así que declinar aquí no aportaría nada, mientras que una
# lista numerada o el fin de una oración ("Section 15. March 2026 …") empezarían
# a perder su fecha de mes + año.
#
# Costo aceptado, medido: un número que no es día con la misma forma ("Section 5, March
# 2026") es indistinguible de un día, así que el barrido también lo declina y el
# tramo más amplio de dateparser ("5, March 2026") enmascara el número de sección junto
# con la fecha. Enmascarar de más un número de cláusula es el intercambio correcto
# frente a filtrar un día.
_DAY_MONTH_SEPARATOR = "[\\s,/\\-\\u2013\\u2014]"
_DAY_LED_MONTH_PREFIX = re.compile(
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?{_DAY_MONTH_SEPARATOR}*$",
    re.IGNORECASE,
)
# Prefijo más ancho que puede abarcar el patrón anterior (" on the 15th of ").
_DAY_LED_PREFIX_WINDOW = 24


def _collect_date_extensions() -> tuple[DateLanguageExtension, ...]:
    """Reúne el ``date_extension`` de cada paquete de idioma registrado.

    Independiente del idioma: el detector no sabe qué idioma aporta qué; solo
    agrega los ``extra_date_patterns`` de cada paquete a su alternancia y consulta
    cada ``suppress``. Los paquetes sin extensión (``date_extension is None``)
    se omiten.
    """
    return tuple(
        pack.date_extension
        for pack in default_registry().all_packs()
        if pack.date_extension is not None
    )


def _build_date_re(extensions: tuple[DateLanguageExtension, ...]) -> re.Pattern[str]:
    patterns = list(_BASELINE_DATE_PATTERNS)
    for extension in extensions:
        patterns.extend(extension.extra_date_patterns)
    return re.compile("|".join(patterns), re.IGNORECASE)


def _build_hint_scoped_date_res(
    extensions: tuple[DateLanguageExtension, ...],
) -> tuple[tuple[re.Pattern[str], DateLanguageExtension], ...]:
    """Compila por separado los patrones con alcance por pista de cada paquete.

    Se mantienen fuera de la alternancia compartida porque solo aplican a un
    documento cuya pista nombra al paquete dueño: una sola expresión compilada
    no podría distinguir qué rama corresponde a qué idioma. Los paquetes sin
    esos patrones se omiten, así que el caso común no agrega ninguna regex.
    """
    return tuple(
        (re.compile("|".join(extension.hint_scoped_date_patterns), re.IGNORECASE), extension)
        for extension in extensions
        if extension.hint_scoped_date_patterns
    )


_DATEPARSER_FALSE_POSITIVES = {"now"}
# Valores que ``dateparser`` puede devolver como si fueran fechas, aunque solo
# sean una palabra o un decimal en el texto fuente.
BARE_YEAR_WORD = frozenset({"year", "año"})
DECIMAL_FRAGMENT_RE = re.compile(r"\d+,\d+")
_UNKNOWN_LANGUAGE_HINTS = {"", "unknown", "und"}
_DATEPARSER_DURATION_UNITS = re.compile(r"\b(?:days?|months?|years?)\b", re.IGNORECASE)
_DATEPARSER_WEEKDAY_NAMES = {
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
}
# Fragmentos que ``dateparser`` convierte en fechas por extensión lingüística,
# pero que en español jurídico son pronombres, referencias relativas, numerales
# o duraciones. Se filtran solo como superficies completas; no afectan fechas
# calendáricas que incluyan día y mes/año.
_DATEPARSER_SPANISH_NON_DATES = frozenset(
    {
        "a mi",
        "a un",
        "a una",
        "ahora",
        "año",
        "día 17 del mes",
        "de 10 días",
        "de un mes",
        "en mi",
        "en un año",
        "mi",
        "15 días",
        "10 días",
        "5 días",
        "a 15 días",
        "a 30 días",
        "un año",
        "vi",
        "domingo",
        "1, 7",
        "1 y 2",
    }
)

# Abreviaturas de día de la semana que dateparser resuelve a una fecha por sí
# solas. Un día de la semana suelto no tiene posición en el calendario, y cada forma
# corta aquí choca con una palabra común en algún idioma en que pueda estar escrito
# el documento (el "su" del español, "his/her", se interpreta como domingo), mientras
# ``search_dates`` corre con ``languages=["es"]`` sin importar el idioma propio del
# documento. En un contrato en español "su" solo se activa en casi todas las oraciones
# (kf-0017). Se descartan sin excepción, igual que ya se trataban los nombres completos.
_DATEPARSER_WEEKDAY_ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "mon",
        "tue",
        "tues",
        "wed",
        "thu",
        "thur",
        "thurs",
        "fri",
        "sat",
        "sun",
        "mo",
        "tu",
        "we",
        "th",
        "fr",
        "sa",
        "su",
    }
)

# Abreviaturas de mes que TAMBIÉN son palabras comunes. Solo estas necesitan un
# filtro: las demás abreviaturas ("feb", "jun", "sep", …) no chocan con nada, así que
# descartarlas costaría recall en frases de horario ("de feb a nov") sin ganar precisión.
#
# "mar" (en español, "mar" = "sea") se descarta con este filtro como las abreviaturas
# de día de la semana, y luego se readmite en el paso de rangos de más abajo cuando
# está en un extremo de un rango cuyo OTRO extremo este detector ya enmascaró ("de mar a
# jun", "Jan to Mar"). Una señal de calendario cercana cualquiera NO basta: la prosa
# legal es densa en fechas, así que "el mar Caribe" a una cláusula de una fecha real sin
# relación conservaría cada "mar" ("sea") que el filtro existe para descartar.
_DATEPARSER_CONTEXTUAL_MONTH_HOMOGRAPHS: frozenset[str] = frozenset({"mar"})

# Forma de rango que devuelve a una homógrafa contextual su lugar: un conector de rango
# que llena todo el hueco entre la abreviatura y un COMPAÑERO de rango, en cualquier
# dirección. Hay dos tipos de compañero válido.
#
# 1. Un tramo de fecha que este detector YA EMITIÓ para el bloque, iniciado por el
#    mes (ver ``_find_range_homographs``). Es la regla principal, y que el extremo
#    lejano sea salida del propio detector es lo que mantiene el vocabulario de los
#    paquetes fuera de este módulo y, aun así, reconoce un extremo que pertenece a
#    el paquete: "junio de 2026" en español califica
#    porque el ``extra_date_patterns`` de cada paquete ya los convirtió en fechas, y
#    un paquete futuro amplía el conjunto de extremos sin costo y sin editar aquí,
#    regla de AGENTS.md que una alternancia explícita de meses no podía cumplir.
#    Además es estrictamente más amplia que buscar meses: "March 2026 to Mar" se
#    filtraba mientras el extremo era una lista de palabras, porque exigía un token
#    de mes SUELTO del otro lado.
#
# 2. Un TOKEN de mes de la base (``_MONTH_EN``). Se necesita porque un rango puede
#    tener una homógrafa con filtro en AMBOS extremos ("Mar to May", "de mar a may"),
#    donde nunca se emite un tramo al cual anclarse y la regla 1 deja visible el rango
#    completo. El vocabulario aquí es la lista base en inglés de este propio módulo, no
#    el léxico de los paquetes: las homógrafas con filtro son en sí abreviaturas con
#    forma inglesa ("mar", "may", "sun"), así que el conjunto que puede aparecer en el
#    extremo lejano de ese par ya está en ``_MONTH_EN``. Agregar un idioma sigue sin
#    requerir edición: un "mars" francés no es el token filtrado "mar", y los NOMBRES
#    de mes de los paquetes llegan a este paso por la regla 1.
#
# Queda como pérdida deliberada el rango mixto SIN AÑO ("de mar a junio",
# "de enero a mar"): un nombre de mes completo sin día ni año no es fecha en ningún
# punto de la canalización, así que no hay tramo al cual anclarse, y tampoco está en el
# vocabulario base. Esa causa raíz vive en el ``date_extension`` de los paquetes, no aquí.
#
# Los meses en español no requieren mención: un extremo en cirílico que SÍ se detecta
# puede anclar una homógrafa como cualquier otro tramo, pero ningún paquete declara un
# conector de rango en español, así que esa forma no se alcanza en la práctica.
#
# Las palabras conectoras son SOLO el conjunto base en inglés. La gramática de rangos de
# cada idioma ("hasta", "fino a") llega por ``range_connectors`` del hook del paquete,
# así que agregar un idioma no edita este módulo: la misma regla que sigue
# ``extra_date_patterns``.
_BASELINE_RANGE_WORD_CONNECTORS: tuple[str, ...] = (
    "to",
    "until",
    "through",
    "through to",
    "up to",
    "till",
)
# Excluye a propósito "y"/"and": "por mar y por tierra" es una conjunción, no un
# rango, y dateparser entrega ese tramo como "mar y".
_MONTH_RANGE_DASH_CONNECTOR = "-|\\u2013|\\u2014"
_RANGE_GAP_GROUP = "range_gap"
_CONTEXTUAL_HOMOGRAPH_ALTERNATION = "|".join(sorted(_DATEPARSER_CONTEXTUAL_MONTH_HOMOGRAPHS))
_CONTEXTUAL_HOMOGRAPH_RE = re.compile(
    rf"\b(?:{_CONTEXTUAL_HOMOGRAPH_ALTERNATION})\b",
    re.IGNORECASE,
)
_UPPERCASE_LETTER = "A-Z\\u00c0-\\u00d6\\u00d8-\\u00de"

# Vecindad en la que se buscan los patrones con ventana de abajo. Holgadamente más que
# su coincidencia más ancha (" through to September" tiene 21 caracteres). Las búsquedas
# pasan esto como ``pos``/``endpos`` en vez de cortar la cadena, así ``\b`` y los
# lookbehind siguen viendo los caracteres fuera de la ventana y un borde no puede simular
# un límite de palabra.
_MONTH_RANGE_WINDOW = 48

# Un rango une dos extremos dentro de UNA oración en UNA línea. El hueco entre ellos
# puede llevar el punto propio de una abreviatura ("Mar. to June 2026"), pero nada que
# termine una oración, o "El plazo vence  junio de 2026. A mar abierto navegamos." leería
# el corte de oración como conector de rango en español y volvería a enmascarar "sea", la
# misma clase de falso positivo que este filtro existe para evitar. Se necesitan tres
# señales, cada una:
#   * un salto de línea: ningún rango cruza líneas, y ``\s+`` en el conector de otro
#     modo se tragaría uno;
#   * un punto que cierra un DÍGITO: un año nunca se abrevia, así que ese punto termina
#     una oración ("2026. a mar"), mientras que un punto después de letras puede formar
#     parte del token extremo ("Mar." / "Dic.");
#   * un punto antes de una palabra con MAYÚSCULA inicial: cubre el mismo corte tras un
#     extremo de letras ("de feb a nov. A mar abierto"), que la regla de dígitos no ve.
# La tercera tiene el costo de un conector con mayúsculas iniciales ("Mar. To June"), que
# es raro frente a la prosa que protege. Se busca con ``pos`` para que el lookbehind vea
# el carácter anterior al hueco.
_RANGE_GAP_SENTENCE_BREAK = re.compile(
    rf"[\r\n]|(?<=\d)\.|[.!?][^\S\r\n]+(?=[{_UPPERCASE_LETTER}])"
)


def _build_range_patterns(
    extensions: tuple[DateLanguageExtension, ...],
) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    """Compila la gramática de rangos a partir de la base y de los conectores de cada paquete.

    Devuelve ``(conector, token_de_mes_después, token_de_mes_antes)``. El primero se
    compara con ``fullmatch`` contra el hueco exacto entre una homógrafa y un tramo
    ya emitido; los otros dos son búsquedas ancladas en la vecindad de la homógrafa
    que buscan un token de mes base a través de un conector.

    Los tres se aplican con ``pos``/``endpos`` sobre el bloque completo y no sobre un
    recorte, para que los lookbehind y ``\\b`` sigan viendo los caracteres de alrededor.
    Por eso el patrón de "después" NO lleva un ``^`` al inicio: ese ancla solo coincide
    en el inicio real de la cadena, así que con un ``pos`` nunca coincidiría y
    deshabilitaba en silencio toda la regla de compañero de la derecha. ``re.match``
    ya ancla en ``pos``. El ``$`` del patrón de "antes" no se ve afectado, porque sí
    coincide en ``endpos``.
    """
    words: list[str] = list(_BASELINE_RANGE_WORD_CONNECTORS)
    for extension in extensions:
        words.extend(extension.range_connectors)
    # Primero las más largas, para que una frase de varias palabras gane a su última
    # palabra: si "a" va antes que "fino a", la búsqueda anclada se conformaría con la
    # rama corta y luego fallaría en el mes que ya no sigue.
    ordered = sorted(set(words), key=lambda word: (-len(word), word))
    alternation = "|".join(
        r"\s+".join(re.escape(part) for part in word.split()) for word in ordered
    )
    # El ``\.?`` inicial absorbe el punto propio de una abreviatura, que queda dentro del
    # hueco y no dentro de ninguno de los dos tokens ("Mar. to June 2026", "Jun. - Mar").
    # ``[^\S\r\n]`` en lugar de ``\s``: un rango nunca cruza líneas, y un ``\s+`` suelto
    # dejaría que el conector se tragara un salto de línea (ver
    # ``_RANGE_GAP_SENTENCE_BREAK``).
    connector = (
        rf"(?:\.?[^\S\r\n]+(?:{alternation})[^\S\r\n]+"
        rf"|\.?[^\S\r\n]*(?:{_MONTH_RANGE_DASH_CONNECTOR})[^\S\r\n]*)"
    )
    # Los patrones con ventana nombran su conector para que quien llama pueda revisar
    # exactamente el hueco que cubre y buscar un corte de oración.
    gap = rf"(?P<{_RANGE_GAP_GROUP}>{connector})"
    return (
        re.compile(connector, re.IGNORECASE),
        re.compile(rf"{gap}(?:{_MONTH_EN})\b", re.IGNORECASE),
        re.compile(rf"\b(?:{_MONTH_EN}){gap}$", re.IGNORECASE),
    )


def _build_range_blocking_prefix_re(
    extensions: tuple[DateLanguageExtension, ...],
) -> re.Pattern[str] | None:
    """Palabras que muestran que una abreviatura protegida NO está ABRIENDO un rango.

    Se reúnen desde los paquetes (``range_blocking_prefixes``), para que ningún
    vocabulario de idioma entre a este módulo. Devuelve ``None`` cuando ningún paquete
    declara ninguna, lo que deja la verificación sin costo para un corpus que no la
    necesita. Se ancla en ``$`` y se usa con ``endpos`` en la homógrafa, así que
    coincide con la palabra que está justo a su izquierda.
    """
    words = sorted({word for extension in extensions for word in extension.range_blocking_prefixes})
    if not words:
        return None
    alternation = "|".join(re.escape(word) for word in words)
    return re.compile(rf"\b(?:{alternation})[^\S\r\n]+$", re.IGNORECASE)


# Una homógrafa que CIERRA un rango termina la frase: después de ella viene un signo
# de puntuación, un salto de línea o el fin del bloque ("a mar.", "to Mar",
# "(de enero de 2026 a mar)"). En cambio, la prosa de destino continúa con una palabra
# que pertenece a la homógrafa — "de junio de 2026 a mar abierto", "a mar
# territorial", "a Mar del Plata" — donde el conector es una preposición de lugar y
# "mar" es el mar. Exigir el cierre es lo que separa ambos casos, y no necesita
# vocabulario: pregunta si algo sigue, no qué.
#
# Solo se consulta cuando el extremo compañero está a la IZQUIERDA. Con el compañero
# a la derecha, la homógrafa ABRE el rango y va seguida del conector, así que "de mar a
# jun", "Mar to May" y "Mar.-Jun. 2026" no se tocan.
#
# Absorbe la regla anterior de nombre propio (una continuación con mayúscula inicial es
# una continuación), así que "a Mar del Plata" sigue siendo prosa solo con esta revisión.
#
# Hay dos rangos válidos que sí continúan con una palabra, y son pérdidas aceptadas:
# "to Mar of the next year" y "a mar del ejercicio". Ambos son poco comunes: un rango que
# cierra con una frase calificadora normalmente escribe el mes completo ("to March of the
# next year"), y el token filtrado es solo la forma de 3 letras. Relajar la regla para
# permitir una palabra de conexión después de la homógrafa los recuperaría, pero
# reabriría una clase peor: "mar de fondo" y "mar de leva" son modismos comunes del
# español, mucho más frecuentes en la prosa que cualquiera de estas frases como rango.
#
# La clase incluye los delimitadores de APERTURA y los guiones, además de los de cierre.
# Un calificador introducido por uno de ellos termina la frase igual que un punto
# ("to Mar (inclusive)", "to Mar - both inclusive", "a mar [ambos inclusive]"). Listar
# solo las mitades de cierre dejaba visibles esos extremos mientras el detector base
# los enmascaraba. Sigue sin vocabulario: nunca se inspecciona lo que sigue al
# delimitador. La prosa de destino no se ve afectada porque una preposición de lugar
# va seguida de una PALABRA, no de un delimitador.
_RANGE_ENDPOINT_TERMINATOR = re.compile(
    "[^\\S\\r\\n]*(?:[.,;:!?()\\[\\]{}\"'\\u00ab\\u00bb\\u2026\\u2013\\u2014-]|[\\r\\n]|\\Z)"
)

# "may" no recibe esa concesión. Es un verbo modal en inglés, tan frecuente en la prosa
# contractual ("Additional services may be engaged", "the Agency may
# terminate") que una fecha dentro de la ventana circundante no prueba nada. Y
# 02_dma_en.docx tiene exactamente esa forma, así que una regla contextual lo convertiría
# en un falso positivo. Una fecha real con "May" lleva un número en el mismo tramo ("by May
# 2026"), que la verificación de dígitos conserva. Esto mantiene la guarda incondicional
# ``normalized == "may"`` que es anterior a kf-0017.
_DATEPARSER_UNCONDITIONAL_MONTH_HOMOGRAPHS: frozenset[str] = frozenset({"may"})

# Conjunciones y preposiciones que dateparser incluye en un tramo así ("y su",
# "and Sun"). Su presencia no debe salvar el tramo del filtro.
_DATEPARSER_ABBREVIATION_CONNECTORS: frozenset[str] = frozenset(
    {
        # es
        "y",
        "e",
        "o",
        "u",
        "de",
        "del",
        "",
        "el",
        "la",
        "al",
        "a",
        # 
        "and",
        "or",
        "of",
        "on",
        "at",
        "to",
        "the",
        
    }
)
# Conectores que ``dateparser`` puede dejar colgando al final de una fecha.
TRAILING_CONNECTORS: frozenset[str] = frozenset(
    {
        "y",
        "e",
        "o",
        "u",
        "de",
        "del",
        "al",
        "a",
        "and",
        "or",
        "of",
        "on",
        "at",
        "to",
        "the",
    }
)
_DATEPARSER_SPELLED_NUMBER = re.compile(
    r"\b(?:"
    # Cardinales en inglés + el único ordinal que aceptamos por accidente
    r"one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|fifteen|thirty|sixty|ninety|fifth|"
    # Cardinales en español: formas flexionadas principales usadas en redacción legal
    r")\s*\(\s*\d+(?:st|nd|rd|th)?",
    re.IGNORECASE,
)
_DATEPARSER_NUMERIC_RANGE = re.compile("\\d+\\s*(?:-|\\u2013)\\s*\\d+")
_DATEPARSER_NUMERIC_REFERENCE = re.compile(r"(?:by\s+the\s+|and\s+)?\d+(?:\.\d+)?(?:st|nd|rd|th)?")
_DATEPARSER_ORDINAL_FRAGMENT = re.compile(
    r"^(?:(?:by|on|of|and)\s+(?:the\s+)?)?\d+(?:st|nd|rd|th)(?:\s+of)?$",
    re.IGNORECASE,
)
_DATEPARSER_TABLE_FRAGMENT = re.compile(r"^(?:\+\s*\d+|\d+\+|\d+\s*/)$")
_DATEPARSER_FREQUENCY_CONTEXT = re.compile(
    r"(?:/\s*(?:mo|month|qtr|quarter)\b|\b(?:flows?|posts?)/mo\b|\bnewsletters?\b)",
    re.IGNORECASE,
)
_MONTH_NAME_RE = re.compile(rf"\b(?:{_MONTH_EN})\b", re.IGNORECASE)
# Fix #7: formas numéricas sueltas ("1500", "7/10", "from 7/10") que dateparser
# interpreta como fecha cuando la ventana de alrededor no trae ningún señal real de año
# o de mes. Admite preposiciones de relleno al inicio porque dateparser a menudo
# extiende de forma voraz el tramo hacia atrás (``"from 7/10"`` en vez de ``"7/10"``).
_MONTH_ES_SIGNAL_RE = re.compile(
    r"\b(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|"
    r"octubre|noviembre|diciembre|ene|feb|abr|jun|jul|ago|sep|sept|set|oct|nov|dic)\b",
    re.IGNORECASE,
)
_BARE_NUMERIC_DATE_LIKE = re.compile(
    r"^(?:(?:from|to|by|until|\s+)?\d{1,4}(?:/\d{1,4})?)$",  # noqa: RUF001
    re.IGNORECASE,
)
_YEAR_NEARBY_RE = re.compile(r"\b(?:19|20)\d{2}\b")


class DateDetector:
    """Detecta menciones de fechas en cualquier parte del documento (política de enmascarar todo).

    Las formas base en español se compilan aquí; las adiciones por idioma (formas de
    fecha extra, conectores de rango y supresores) se reúnen del hook ``date_extension``
    de cada paquete de idioma registrado al momento de construir el objeto, así que este
    detector no tiene ramas específicas de ningún idioma.
    """

    name: str = "date"
    token_type: TokenType = TokenType.DATE
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def __init__(self) -> None:
        self._extensions = _collect_date_extensions()
        self._date_re = _build_date_re(self._extensions)
        self._hint_scoped_date_res = _build_hint_scoped_date_res(self._extensions)
        (
            self._range_connector_re,
            self._range_month_after_re,
            self._range_month_before_re,
        ) = _build_range_patterns(self._extensions)
        self._range_blocking_prefix_re = _build_range_blocking_prefix_re(self._extensions)

    def _iter_date_matches(self, text: str, hint_codes: set[str]) -> Iterator[re.Match[str]]:
        """Barrido global con expresiones regulares y luego los patrones con alcance por pista de cada paquete que apliquen.

        Una coincidencia de mes + año se omite cuando un día la antecede, para que el
        tramo más completo de dateparser conserve el día (ver ``_DAY_LED_MONTH_PREFIX``).
        """
        for match in self._date_re.finditer(text):
            if match.groupdict().get(
                _MONTH_YEAR_GROUP
            ) is not None and _DAY_LED_MONTH_PREFIX.search(
                text, max(0, match.start() - _DAY_LED_PREFIX_WINDOW), match.start()
            ):
                continue
            yield match
        for pattern, extension in self._hint_scoped_date_res:
            if _extension_is_hinted(extension, hint_codes):
                yield from pattern.finditer(text)

    def _has_span_partner(
        self,
        text: str,
        taken: list[tuple[int, int]],
        start: int,
        end: int,
    ) -> tuple[bool, bool]:
        """Indica si un tramo de fecha ya emitido está a un conector de rango de ``text[start:end]``.

        Devuelve ``(partner_after, partner_before)``: un compañero a la DERECHA de la
        homógrafa y otro a su IZQUIERDA, respectivamente.
        """
        partner_after = False
        partner_before = False
        for span_start, span_end in taken:
            # El extremo de un rango de MES nombra un mes, así que su superficie empieza
            # con una palabra ("junio de 2026", "March 2026", "jun"). Una fecha numérica o
            # que empieza por el día ("2026", "15 de marzo de 2026") es otra forma, y que
            # quede a una preposición de la homógrafa es mucho más a menudo prosa común
            # que un horario: "el paso por mar hasta 2026" y "la travesía por mar a 15 de
            # marzo de 2026" significan ambas "mar" (el mar). Revisar la forma de la salida
            # propia de este detector no necesita vocabulario de meses.
            if not text[span_start].isalpha():
                continue
            # ``pos``/``endpos`` en lugar de un recorte, para que el lookbehind de la
            # revisión del hueco vea el carácter que precede al hueco: el punto de un año
            # termina una oración, el de una abreviatura no.
            if (
                span_start >= end
                and self._range_connector_re.fullmatch(text, end, span_start)
                and _range_gap_is_unbroken(text, end, span_start)
            ):
                partner_after = True
            elif (
                span_end <= start
                and self._range_connector_re.fullmatch(text, span_end, start)
                and _range_gap_is_unbroken(text, span_end, start)
            ):
                partner_before = True
        return partner_after, partner_before

    def _find_range_homographs(
        self,
        text: str,
        taken: list[tuple[int, int]],
    ) -> list[tuple[int, int]]:
        """Offsets of contextual homographs at one end of an explicit month range.

        Recorre cada aparición de homografía del bloque, no solo la vecindad de los
        tramos emitidos: un rango puede tener una homografía protegida en ambos extremos
        ("Mar to May"); en ese caso no existe ningún tramo alrededor del cual buscar y todo
        el rango quedaría visible.

        Una homografía se conserva cuando un conector de rango llena todo el hueco entre
        ella y un compañero de rango (un tramo de fecha emitido que empieza por el mes, o
        un token de mes base), y, para un compañero a la izquierda, cuando la homografía
        no encabeza un nombre propio ("junio de 2026 a Mar del Plata").

        Devuelve los desplazamientos solo del TOKEN de la homografía, nunca del tramo más
        amplio que dateparser pudo ofrecer: el conector que arrastra ("mar a") pertenece a
        la oración, no a la fecha.
        """
        found: list[tuple[int, int]] = []
        for match in _CONTEXTUAL_HOMOGRAPH_RE.finditer(text):
            start, end = match.span()
            if any(start < t_end and end > t_start for t_start, t_end in taken):
                continue  # ya está dentro de un tramo enmascarado ("15 Mar 2026", "Mar. 2026")
            partner_after = _month_token_partner(
                self._range_month_after_re.match(text, end, end + _MONTH_RANGE_WINDOW),
                text,
            )
            partner_before = _month_token_partner(
                self._range_month_before_re.search(
                    text, max(0, start - _MONTH_RANGE_WINDOW), start
                ),
                text,
            )
            if not (partner_after and partner_before):
                span_after, span_before = self._has_span_partner(text, taken, start, end)
                partner_after = partner_after or span_after
                partner_before = partner_before or span_before
            # Un compañero a la derecha significa que la homografía ABRE el rango, algo que
            # contradice una preposición de medio o de lugar delante de ella: "por mar
            # hasta junio de 2026" es carga por mar hasta junio. El vocabulario de eso lo
            # aportan los paquetes (``range_blocking_prefixes``); un rango genuino no tiene
            # preposición ("Mar to May") o tiene un inicio que ningún paquete lista ("de mar a
            # junio"). Solo se afecta la dirección de apertura; un extremo de cierre lo
            # gobierna el terminador.
            if partner_after and self._range_blocking_prefix_re is not None:
                if self._range_blocking_prefix_re.search(
                    text, max(0, start - _MONTH_RANGE_WINDOW), start
                ):
                    partner_after = False
            # ``match`` con ``pos`` para que ``\Z`` signifique el fin del BLOQUE, no el fin de
            # un recorte de ventana; un extremo que cierra el bloque queda terminado.
            if partner_after or (
                partner_before and _RANGE_ENDPOINT_TERMINATOR.match(text, end) is not None
            ):
                found.append((start, end))
        return found

    def _is_suppressed(
        self,
        raw: str,
        text: str,
        start: int,
        end: int,
        hint_codes: set[str],
    ) -> bool:
        return any(
            _extension_applies_to_hint(ext, hint_codes) and ext.suppress(raw, text, start, end)
            for ext in self._extensions
        )

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        hint_codes = _language_hint_codes(context.get("language_hint"))
        entities: list[Entity] = []
        for block in blocks:
            taken: list[tuple[int, int]] = []

            # 1) Barrido con expresiones regulares para formas numéricas canónicas y de mes completo.
            for match in self._iter_date_matches(block.text, hint_codes):
                start, end = match.start(), match.end()
                # La pasada con alcance por pista corre después de la global, así que una
                # coincidencia con alcance puede caer dentro de un tramo ya reclamado ("15 set 2026").
                if any(start < t_end and end > t_start for t_start, t_end in taken):
                    continue
                if self._is_suppressed(match.group(0), block.text, start, end, hint_codes):
                    continue
                if _is_spanish_non_date(match.group(0)):
                    continue
                taken.append((start, end))
                entities.append(
                    Entity(
                        type=TokenType.DATE,
                        text=match.group(0),
                        span=TextSpan(block_id=block.block_id, start=start, end=end),
                        detector=self.name,
                    )
                )

            # 2) dateparser para las formas de lenguaje natural que el regex no alcanza
            # 
            results = search_dates(block.text, languages=["es"]) or []
            for raw, _parsed in results:
                # Reclama la siguiente aparición *no reclamada* de esta cadena. Un find()
                # ingenuo, sin desplazamiento inicial, manda cada repetición de la misma fecha
                # a la primera posición, así que una fecha real posterior colapsa sobre un
                # tramo ya tomado y se filtra. Hay que avanzar más allá de los tramos reclamados.
                idx = -1
                search_from = 0
                while True:
                    found = block.text.find(raw, search_from)
                    if found < 0:
                        break
                    end = found + len(raw)
                    if any(found < t_end and end > t_start for t_start, t_end in taken):
                        search_from = found + 1
                        continue  # esta aparición ya está tomada: prueba la siguiente
                    idx = found
                    break
                if idx < 0:
                    continue
                end = idx + len(raw)
                if self._is_suppressed(raw, block.text, idx, end, hint_codes):
                    continue
                if _is_spanish_non_date(raw):
                    continue
                if _is_dateparser_false_positive(raw, block.text, idx, end):
                    continue
                kept = _trim_trailing_connectors(raw)
                kept_normalized = kept.strip(" \t\n\r.,;:()[]{}\"'")
                if (
                    not kept_normalized
                    or kept_normalized.casefold() in BARE_YEAR_WORD
                    or DECIMAL_FRAGMENT_RE.fullmatch(kept_normalized)
                ):
                    continue
                end = idx + len(kept)
                if _is_spanish_non_date(kept):
                    continue
                taken.append((idx, end))
                entities.append(
                    Entity(
                        type=TokenType.DATE,
                        text=kept,
                        span=TextSpan(block_id=block.block_id, start=idx, end=end),
                        detector=self.name,
                    )
                )

            # 3) Pasada de rangos: una homógrafa de mes contextual descartada en el paso 2 sí es
            #    una fecha real cuando un conector de rango la une a un tramo que los pasos 1-2
            #    enmascararon ("de mar a junio de 2026", "March 2026 to Mar") o a un token de
            #    mes base ("Mar to May"). Corre al final para que se conozcan todos los tramos del
            #    bloque: el extremo puede encontrarlo cualquiera de las dos etapas, y en "enero de
            #    2026 a mar" dateparser nunca ofrece la homógrafa como tramo propio (devuelve
            #    "2026 a mar", que se solapa con el extremo y se descarta arriba), así que esta
            #    pasada tiene que sintetizar el token por sí misma.
            for start, end in self._find_range_homographs(block.text, list(taken)):
                taken.append((start, end))
                entities.append(
                    Entity(
                        type=TokenType.DATE,
                        text=block.text[start:end],
                        span=TextSpan(block_id=block.block_id, start=start, end=end),
                        detector=self.name,
                    )
                )
        return entities


def _range_gap_is_unbroken(text: str, gap_start: int, gap_end: int) -> bool:
    """Indica si ``text[gap_start:gap_end]`` une dos extremos de rango sin un corte.

    Se busca con ``pos`` en lugar de un recorte: la regla de dígitos de
    ``_RANGE_GAP_SENTENCE_BREAK`` es un lookbehind sobre el carácter justo antes del
    hueco, que un recorte ocultaría.
    """
    return _RANGE_GAP_SENTENCE_BREAK.search(text, gap_start, gap_end) is None


def _month_token_partner(match: re.Match[str] | None, text: str) -> bool:
    """Indica si un token de mes base está al otro lado de un hueco sin cortes respecto a una homógrafa."""
    if match is None:
        return False
    return _range_gap_is_unbroken(text, *match.span(_RANGE_GAP_GROUP))


def _language_hint_codes(language_hint: object) -> set[str]:
    """Interpreta una pista positiva del documento conservando el comportamiento heredado para pistas desconocidas."""
    if not isinstance(language_hint, str):
        return set()
    normalized = language_hint.casefold().strip()
    if normalized in _UNKNOWN_LANGUAGE_HINTS:
        return set()
    return {
        part
        for part in normalized.replace(",", "+").split("+")
        if part and part not in _UNKNOWN_LANGUAGE_HINTS
    }


def _extension_is_hinted(
    extension: DateLanguageExtension,
    hint_codes: set[str],
) -> bool:
    """Exige una pista POSITIVA que nombre este paquete, a diferencia de ``_extension_applies_to_hint``.

    Existen los ``hint_scoped_date_patterns`` porque la forma es una palabra corriente en
    otro idioma soportado, así que el respaldo heredado para pistas desconocidas los
    anularía: sin pista, una abreviatura aislada seguiría reescribiendo prosa fuera de contexto.
    ``core.pipeline`` ya razona así para los paquetes add-on ("sin pista, los paquetes
    add-on se filtrarían a documentos en inglés"), y pide a cada formato detectar un
    idioma; una pista desconocida es el caso raro, y su costo es una sola forma de
    abreviatura sin día, no una oración corrompida.
    """
    return bool(hint_codes) and not hint_codes.isdisjoint(extension.parse_languages)


def _extension_applies_to_hint(
    extension: DateLanguageExtension,
    hint_codes: set[str],
) -> bool:
    """Conserva el comportamiento heredado para pistas desconocidas y aísla las pistas positivas de idioma."""
    return (
        not hint_codes
        or not extension.parse_languages
        or not hint_codes.isdisjoint(extension.parse_languages)
    )


def _is_bare_date_abbreviation(normalized: str) -> bool:
    """Verdadero para una abreviatura de fecha sin número que actúa como palabra corriente.

    ``"su"``, ``"y su"``, ``"may"``, ``"mar"``, ``"mar a"`` -> True: un día de la
    semana suelto no tiene posición en el calendario, y cada una de estas formas también es
    una palabra corriente (posesivo en español, modal en inglés, "mar" en español), tan
    frecuente en la prosa que una fecha cercana no prueba nada. Una homógrafa contextual que
    de verdad es extremo de rango se recupera después con
    :func:`_find_range_homographs`, que necesita que el OTRO extremo del rango ya esté
    enmascarado: la única evidencia lo bastante fuerte aquí.

    ``"15 mar 2026"``, ``"sun, 15 march 2026"``, ``"by may 2026"`` -> False: un número
    dentro del tramo vincula la abreviatura con una fecha real del calendario.
    """
    if any(ch.isdigit() for ch in normalized):
        return False
    tokens = re.findall(r"[^\W\d_]+", normalized, re.UNICODE)
    if not tokens:
        return False
    abbreviations = (
        _DATEPARSER_WEEKDAY_ABBREVIATIONS
        | _DATEPARSER_UNCONDITIONAL_MONTH_HOMOGRAPHS
        | _DATEPARSER_CONTEXTUAL_MONTH_HOMOGRAPHS
    )
    if not any(token in abbreviations for token in tokens):
        return False
    return all(
        token in abbreviations or token in _DATEPARSER_ABBREVIATION_CONNECTORS for token in tokens
    )


def _is_dateparser_false_positive(raw: str, text: str, start: int, end: int) -> bool:
    if (start > 0 and text[start - 1].isalnum()) or (end < len(text) and text[end].isalnum()):
        return True
    normalized = raw.strip(" \t\n\r.,;:()[]{}\"'“''”«»").casefold()
    if normalized in _DATEPARSER_FALSE_POSITIVES or len(normalized) <= 1:
        return True
    if normalized in _DATEPARSER_SPANISH_NON_DATES:
        return True
    left_context = text[max(0, start - 60) : start]
    right_context = text[end : min(len(text), end + 60)]
    has_calendar_signal = _has_calendar_signal(raw)
    if not has_calendar_signal:
        if re.search(
            r"(?:\bart[ií]?culos?|\barts?\.?|\bfracci[oó]n(?:es)?|\bp[aá]rrafos?|\bnumeral|\binciso|\bdecreto|\bley|\bc[oó]digo|\breglamento|\bconstituci[oó]n|\bdiario\s+oficial|\bjurisprudencia|\btesis|\bpleno|\btribunal|\bsala|\badministraci[oó]n|\bauditor[ií]a|\bexpediente|\boficio|\bacuerdo|\bcircula[r]?)\b",
            left_context,
            re.IGNORECASE,
        ):
            return True
        if re.fullmatch(r"[\"“'«»]?\s*\d{1,4}\s*[\"”'«»]?", raw.strip()):
            return True
    if "$" in raw or "%" in raw:
        return True
    # Familia A: un decimal con coma suelto ("14,7", "2022,5") es un número decimal en
    # español, nunca una fecha: las fechas en español usan "." (o nombres de mes), no ",".
    # Se aplica incondicionalmente: una parte entera con forma de año ("2022,5") de otro modo
    # satisfaría la verificación de señal de calendario y omitiría la guarda de abajo.
    if DECIMAL_FRAGMENT_RE.fullmatch(normalized):
        return True
    # Familia D: un tramo sin número formado solo por abreviaturas de fecha y conectores,
    # que actúa como palabra corriente y no como fecha: "su" / "y su" en español (día de
    # la semana), "may" (modal en inglés), "mar" ("sea" en español). Generaliza el caso
    # único ``normalized == "may"`` que reemplaza. Una fecha real conserva su número dentro
    # del tramo ("15 Mar 2026"), lo que preserva la verificación de dígitos; una homógrafa
    # contextual que es extremo de rango genuino la restaura la pasada de rangos en
    # ``DateDetector.detect``.
    if _is_bare_date_abbreviation(normalized):
        return True
    if normalized in _DATEPARSER_WEEKDAY_NAMES:
        return True
    # no es una fecha (no lleva número).
    if normalized in BARE_YEAR_WORD:
        return True
    if ":" in raw:
        return True
    left_context = text[max(0, start - 48) : start]
    right_context = text[end : min(len(text), end + 48)]
    context = f"{left_context}{raw}{right_context}"
    has_calendar_signal = _has_calendar_signal(raw)
    if not has_calendar_signal:
        # Un número seguido de inmediato por un signo de porcentaje es un porcentaje
        # ("Anticipo (50 %)"), no una fecha, aunque una fecha real esté en la misma celda
        # y de otro modo satisfaría la verificación de la ventana de contexto.
        if right_context.lstrip().startswith("%"):
            return True
        if _DATEPARSER_TABLE_FRAGMENT.fullmatch(normalized):
            return True
        # Mantén esto independiente de `_has_date_context`: en las tablas de KPI el fragmento
        # de frecuencia puede estar junto a una fecha real de mes/año, pero el fragmento en sí
        # (`+ 3 newsletters/mo`) sigue sin ser una fecha.
        if "\u00d7" in raw or _DATEPARSER_FREQUENCY_CONTEXT.search(context):
            return True
        if _DATEPARSER_ORDINAL_FRAGMENT.fullmatch(normalized) and not _has_date_context(
            left_context, right_context
        ):
            return True
    if _DATEPARSER_NUMERIC_RANGE.fullmatch(normalized):
        return True
    if re.fullmatch(r"at\s+\d{3,6}", normalized):
        return True
    if _DATEPARSER_NUMERIC_REFERENCE.fullmatch(normalized):
        if re.search(r"\bsuite\s*$", left_context, re.IGNORECASE):
            return True
        if re.search(
            r"^\s*(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|"
            r"Lane|Ln\.?|Drive|Dr\.?|Way|Place|Pl\.?|Court|Ct\.?)\b",
            right_context,
            re.IGNORECASE,
        ):
            return True
        if _DATEPARSER_DURATION_UNITS.search(context) or re.search(
            r"\bbusiness\s+day\b|\bcalendar\s+days?\b",
            context,
            re.IGNORECASE,
        ):
            return True
        if re.search(r"\bsections?\b", left_context, re.IGNORECASE):
            return True
    if _DATEPARSER_DURATION_UNITS.search(raw) and not _MONTH_NAME_RE.search(raw):
        return True
    if _DATEPARSER_SPELLED_NUMBER.search(context):
        if not _has_calendar_signal(raw):
            return True
    if normalized.startswith("of ") and not _MONTH_NAME_RE.search(raw):
        return True
    if _BARE_NUMERIC_DATE_LIKE.fullmatch(normalized):
        # Un año suelto 19xx/20xx (con o sin una preposición inicial como
        # "in"). La verificación de la ventana de contexto lo descartaría de otro modo,
        # porque el año queda dentro de ``raw`` y se excluye de ``left_context`` /
        # ``right_context``.
        if _YEAR_NEARBY_RE.search(normalized):
            return False
        if not _has_date_context(left_context, right_context):
            return True
    return False


def _is_spanish_non_date(raw: str) -> bool:
    normalized = raw.strip(" \t\n\r.,;:()[]{}\"'“''”«»").casefold()
    return normalized in _DATEPARSER_SPANISH_NON_DATES


def _has_calendar_signal(text: str) -> bool:
    return bool(
        _YEAR_NEARBY_RE.search(text)
        or _MONTH_NAME_RE.search(text)
        or _MONTH_ES_SIGNAL_RE.search(text)
    )


def _has_date_context(left_context: str, right_context: str) -> bool:
    """Verdadero cuando la ventana circundante trae una señal de año o de mes.

    Los numéricos sueltos como ``7/10`` o ``1500`` son ambiguos: dateparser los marca
    como fechas aunque el documento los use como razón o cantidad. Anclarse en un año
    real (``19xx``/``20xx``) o en un nombre de mes (/es) conserva las frases de fecha
    reales y descarta el ruido numérico suelto.
    """

    window = f"{left_context}\n{right_context}"
    return _has_calendar_signal(window)


def _trim_trailing_connectors(raw: str) -> str:
    """Quita las preposiciones o conjunciones colgantes al final que
    dateparser adjuntó a un tramo de fecha.

    """
    trimmed = raw.rstrip()
    while True:
        m = re.search(r"\s+(\S+)$", trimmed)
        if m is None:
            break
        last = m.group(1).strip(".,;:()[]«»\"'").casefold()
        if last in TRAILING_CONNECTORS:
            trimmed = trimmed[: m.start()].rstrip()
            continue
        break
    return trimmed
