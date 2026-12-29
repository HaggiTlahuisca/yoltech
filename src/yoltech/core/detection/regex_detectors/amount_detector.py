# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de montos monetarios: opt-in, solo números con marcador de moneda.

Por qué es opt-in (``YoltechConfig.mask_amounts``, por defecto ``False``):
los montos numéricos son lo que hace que un contrato censurado siga siendo legible,
y la nota de la versión 0.2.20 prometió de forma explícita que permanecen visibles.
El litigio civil y mercantil es la excepción: ahí el monto en controversia *es* el
dato sensible, así que un abogado que comparte una copia censurada con un tercero o
una herramienta de IA necesita una forma de activarlo. Por eso el detector se
autorregula con la configuración igual que ``AddressDetector`` controla
``mask_countries`` (``ner_detectors/address.py``): el registro no conoce la bandera.

Alcance: **solo** números que llevan un marcador de moneda explícito. Un número
suelto nunca es un monto aquí: "Indicador para el período: 2022 - 360 000",
"Invoice 2022-360000" y "Contrato No. 123/2022" deben quedar intactos aunque la
bandera esté activa, y un monto escrito con palabras ("tres millones quinientos mil
pesos") queda fuera de alcance por diseño y se rastrea por separado.

Limitación conocida, deliberada: los marcadores son un conjunto **curado** de símbolos,
códigos ISO 4217 y palabras de moneda, no el estándar completo; ver ``_ISO_CODES``
para saber por qué aceptar cada código inventaría montos falsos a partir de texto
en mayúsculas. Una moneda fuera del conjunto significa que el monto **no se censura**;
nunca significa que se censure de forma parcial. Lo mismo aplica a la gramática de
números: conoce los separadores de miles listados en "Caracteres separadores" y,
ante una forma que no puede consumir completa, no coincide en lugar de censurar un
prefijo.

**El span cubre solo el valor numérico: el marcador es contexto necesario pero nunca
se censura**, y en un rango cubre ambos extremos y el separador.
"$3,500,000.00" pasa a "$[AMOUNT_1]", no a "[AMOUNT_1]"; "$1,500-2,000" pasa a
"$[AMOUNT_1]", no a "$[AMOUNT_1]-2,000". El marcador es la *etiqueta* del valor, y
censurar el valor dejando legible la etiqueta es el criterio que este repositorio ya
adoptó en la 0.6.3, donde un encabezado "Colonia:" sigue visible junto a la colonia
censurada. También es lo que mantiene legible ``[NUMBER_N]`` como dinero: si el
marcador se tragara, un documento censurado no podría distinguir un monto de un
número de contrato o una cantidad, que es exactamente la objeción que obligaría a
crear un nuevo ``TokenType``.

La prioridad es 62: ARRIBA de ``date`` (60), debajo de ``address`` (65) y de todo
identificador validado. Un falso positivo de ``date`` sobre los dígitos de un monto
antes ganaba el traslape y eliminaba el monto por completo, dejando la cifra legible;
ver ``conflict_resolution._CORE_DETECTOR_PRECEDENCE`` para la medición, y
``_NOT_A_LONGER_RUN`` más abajo para lo que mantiene a salvo una fecha real en el
otro sentido.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from yoltech.core.models import YoltechConfig, Entity, TextBlock, TextSpan, TokenType

# --- Vocabulario de monedas --------------------------------------------------
# Un subconjunto CURADO de ISO 4217, no el estándar completo; la diferencia es una
# decisión de diseño deliberada, no pereza. Varios códigos ISO son palabras comunes
# del inglés en mayúsculas: ALL (lek albanés), TRY (lira turca), AMD (dram armenio),
# SAR (riyal saudí), además de DID, MAD, LAK y otros. Un encabezado en mayúsculas o
# una sigla junto a un número ("ALL 2022 FIGURES", "TRY 500 TIMES") anclaría un monto
# falso, y todo el contrato de este detector es que un número necesita un marcador de
# moneda auténtico antes de censurarse.
#
# Por eso la lista son las monedas principales más las que un documento piloto usa en
# la práctica, ordenadas y sin duplicados, y no debe crecer hasta convertirse en un
# diccionario. Algunos miembros siguen siendo palabras en inglés (CAD como computer-aided
# design, COP, PEN, RUB): se aceptan porque solo se activan justo junto a un número, la
# bandera es opt-in y, en este caso, censurar de más una cantidad es el lado seguro. Una
# moneda FUERA de esta lista simplemente no se censura: una censura opt-in omitida, nunca
# una parcial, y se documenta como limitación en el CHANGELOG y en el catálogo de
# detectores.
#
# Estos son datos del núcleo independientes del idioma: un código de moneda no forma
# parte de la gramática de ningún idioma, NO es vocabulario de un paquete de idioma.
_ISO_CODES = (
    "AED|ARS|AUD|BRL|CAD|CHF|CLP|CNY|COP|CZK|DKK|EUR|GBP|HKD|HUF|ILS|INR|JPY"
    "|KRW|KZT|MXN|NOK|NZD|PEN|PLN|RUB|SEK|SGD|UAH|USD|UYU|ZAR"
)

# Solo mayúsculas y acotado por letras: "USDA" no es una moneda, y un "usd" en
# minúsculas dentro de la prosa tampoco. ``(?![A-Za-z])`` en lugar de ``\b`` a la derecha
# para que "USD12,500" sin espacio siga coincidiendo.
_ISO_CODE = rf"(?:{_ISO_CODES})(?![A-Za-z])"

# Se conserva como tupla y como clase: ``unsupported_currency_markers`` necesita
# preguntar "¿este símbolo es de los nuestros?" sobre un solo carácter.
_SUPPORTED_SYMBOLS = ("$", "€", "£", "¥", "₽")
_SYMBOL = rf"[{''.join(_SUPPORTED_SYMBOLS)}]"
# Formas con prefijo latinoamericano: "MX$1,250,000", "US$3,500", "R$900". Solo "$"
# admite prefijo; "MX€" no existe.
_LEADING_MARKER = rf"(?:\b(?:MX|US|R)\$|{_SYMBOL}|(?<![A-Za-z]){_ISO_CODE})"

# Palabra de moneda inmediatamente después del número. No distingue mayúsculas porque la
# prosa las usa a mitad de oración; la forma más larga va primero para que "рублей" no se corte a "руб".  # noqa: RUF003
# ``M.N.`` (moneda nacional) se omite a propósito: va al final de un monto escrito con
# palabras ("... mil pesos 00/100 M.N."), y aceptarlo convertiría la fracción
# "00/100" en un monto.
_CURRENCY_WORD = (
    r"(?i:рублей|рубля|руб\.|руб\b|pesos\b|peso\b|euros\b|euro\b"  # noqa: RUF001
    r"|dólares\b|dolares\b|dollars\b)"
)

# Un marcador final puede ser un código ISO, un símbolo (europeo "1.234,56 €") o una
# palabra de moneda. El match lo consume — para que un número siguiente no pueda
# reutilizarlo como su propio marcador inicial — pero queda FUERA del span emitido.
_TRAILING_MARKER = rf"(?:{_ISO_CODE}|{_SYMBOL}|{_CURRENCY_WORD})"

# --- Caracteres separadores ------------------------------------------------
# Se declaran como CUERPOS de clases de caracteres y luego se componen, de modo que la
# gramática de números y la guarda que la protege se construyen con las mismas dos
# cadenas. Un separador no se le puede enseñar a la gramática sin que aparezca también
# en la guarda; esa es la propiedad estructural que cierra esta clase de defecto de una
# vez por todas, en lugar de cubrir tres caracteres concretos.
#
# Cada separador se escribe como escape ``\uXXXX`` (``re`` los lee dentro de un patrón
# crudo): un NBSP, un espacio fino sin salto o un espacio fino literal es invisible en un
# diff y en la revisión, que es como se pasaron por alto en primer lugar.
#
# Los separadores APRETADOS unen dos grupos de dígitos sin espacio entre ellos: el punto
# decimal y la coma, y el apóstrofo suizo en AMBAS formas — U+2019 tipográfico y U+0027
# ASCII — porque el autocorrector de un procesador de texto decide cuál de las dos
# termina en el documento ("1\u2019234.50", "1'234.50").
_TIGHT_SEP_BODY = r".,'\u2019"
# Los separadores EN BLANCO son la familia de espacios: espacio normal, NBSP, espacio
# fino sin salto U+202F y espacio fino U+2009 — los cuatro que usa un tipógrafo o una
# exportación de hoja de cálculo para los miles ("1\u202f234,50"). Nunca ``\s``: un
# separador de grupo no debe cruzar un salto de línea, o dos cifras en renglones
# consecutivos se pegarían en un solo span.
_BLANK_SEP_BODY = r" \u00a0\u202f\u2009"
# Cualquier cosa que no sea alfanumérica ni espacio en blanco: UN carácter, expresado como
# PROPIEDAD y no como lista. Es la cuarta vez que el mismo defecto llega por un carácter que
# nadie había listado: el marcador dentro del span, el rango con guion, el apóstrofo suizo
# y los espacios Unicode, y ahora U+066C, una coma de ancho completo y un pipe ASCII común
# provenientes de una tabla de PDF. Una lista solo puede ser tan larga como el último reporte
# de error; la propiedad también cubre los caracteres en los que nadie ha pensado.
#
# ``_`` se escribe explícitamente porque ``\w`` lo cuenta como carácter de palabra, así que
# ``[^\s\w]`` por sí solo no detectaría "1_234". Ambas alternativas ocupan un carácter de
# ancho, lo que permite usarla dentro de un lookbehind de ancho fijo.
_PUNCT = r"(?:[^\s\w]|_)"

_TIGHT_SEP = rf"[{_TIGHT_SEP_BODY}]"
_BLANK = rf"[{_BLANK_SEP_BODY}]"
# Los separadores de miles son la unión de las dos familias. El separador DECIMAL
# sigue siendo ``[.,]``: una fracción nunca se introduce con apóstrofo ni con espacio.
_GROUP_SEP = rf"[{_TIGHT_SEP_BODY}{_BLANK_SEP_BODY}]"

# Un signo justo delante de los dígitos. Los abonos, devoluciones, pérdidas y saldos
# negativos son normales en un anexo financiero, y un guion ASCII ahí solía cancelar el
# match por completo — la gramática lee "-" como separador de rango —, así que "$-1,000"
# quedaba sin censurar y sin advertencia, aunque su marcador sí está soportado.
#
# Guion ASCII "-", signo menos U+2212 y "+". Igual que el marcador de moneda, el signo se
# consume pero queda FUERA del span emitido: "$-1,000" se muestra como "$-[AMOUNT_1]", lo
# que oculta la magnitud y mantiene el documento legible como abono. La forma contable con
# paréntesis "($1,000)" ya funcionaba y no se toca.
#
# Debe ir INMEDIATAMENTE antes de los dígitos, sin espacio en blanco. Un guion seguido de
# espacio es separador de rango o viñeta de lista, no signo, y "$ - 1,000" no debe leerse
# como uno. El signo solo se reconoce justo después del marcador (rama 1) o justo al inicio
# del valor (rama 2), nunca dentro de ``_VALUE``, así que el segundo extremo de
# "$1,500-2,000" nunca puede releerse como un número con signo propio.
_SIGN = r"[-\u2212+]"

# El espacio entre un marcador y los dígitos. Una secuencia ACOTADA de espacio horizontal,
# deliberadamente una clase distinta de ``_GROUP_SEP``: el texto extraído de PDF y OCR
# está lleno de espacios dobles y tabuladores, y justo esos son los documentos que esta
# función existe para censurar antes de compartirlos. Con un solo espacio dejaba
# "USD  10,000" y "USD\t10,000" sin censurar — y sin marcar, porque el escaneo de
# advertencias reutiliza esta misma constante.
#
# El tabulador es un espacio, pero NUNCA un separador de miles: "1\t234" son dos celdas de
# tabla, no un número, así que ``_GROUP_SEP`` se mantiene estrecha y solo crece esta clase.
#
# Acotada en lugar de ``*``, y sin salto de línea en la clase. Sin límite, un marcador
# alcanzaría toda una fila de tabla hasta un número no relacionado, y un salto de línea
# uniría un encabezado de moneda con la primera cifra de la línea siguiente — el mismo
# razonamiento que mantiene ``\s`` fuera de las clases separadoras. Verificado: no se cruza
# ninguna forma de salto de línea, incluidos "USD \n 10,000" y "USD\t\n10,000".
#
# TRES, no más, y el límite es un juicio sobre tablas, no una medición. Los seis documentos
# de ``docs/examples`` no son sensibles a él — 29 montos y cero advertencias con cualquier
# límite de 1 a 16 — así que el número se eligió para las formas que los ejemplos NO
# contienen. Tres cubre todos los casos reportados (dos espacios, un tabulador, " \t ") y
# queda bastante lejos del hueco que produce una columna alineada de PDF. Una cifra más
# ancha separada por un hueco real queda entonces SIN censurar y CON advertencia, en lugar
# de censurarse; es la mitad más segura del intercambio: una advertencia bloquea la descarga
# en modo estricto, mientras que un marcador que cruza una columna censuraría el número
# equivocado sin avisar.
_HGAP_BODY = _BLANK_SEP_BODY + r"\t"
_GAP = rf"[{_HGAP_BODY}]{{0,3}}"

# El margen que usan los barridos de REPORTE, y es deliberadamente MAYOR que el de la
# detección. Los dos no deben ser iguales: la advertencia existe para captar una cifra
# que la gramática rechazó, así que cualquier margen que la detección descarte debe
# seguir siendo visible para la advertencia; si no, la cifra queda sin enmascarar Y sin
# marcar, y el modo estricto no puede bloquear la descarga. Esa es la razón de que la
# advertencia sea ``risky``. Medido: con el límite de detección en tres, una columna
# alineada con un canal de cuatro espacios pasaba desapercibida en ambos sentidos hasta
# que esto existió. Sigue acotado y sin saltos de línea, por la misma razón de tablas.
#
# Dieciséis es el punto donde "un marcador junto a una cifra" deja de ser cierto: más
# allá son dos columnas de tabla, y un ENCABEZADO de moneda sobre una columna no es un
# marcador por cifra, así que reportarlo sería una falsa alarma y no una captura. Un
# margen mayor que este no se enmascara ni se advierte — medido con veinte espacios —,
# y eso es una limitación documentada, no un hueco que el límite esconda. Subirlo
# cambia una captura más amplia por advertencias falsas en líneas como "Total en USD
#        (ver anexo 123)", y una advertencia falsa bloquea la descarga en modo estricto.
_WARN_GAP = rf"[{_HGAP_BODY}]{{0,16}}"

# Un rango conserva AMBOS límites en una sola entidad. Enmascarar solo el primero dejaba
# legible el límite superior —"$1,500-2,000" se mostraba como "$[AMOUNT_1]-2,000"—, y en
# una reclamación por daños la mitad que sobrevive es la cifra mayor. Un rango con marcador
# al final era aún peor: "1.500-2.000 руб." no coincidía con nada, porque el primer límite no  # noqa: RUF003
# está junto al marcador y el segundo queda bloqueado por el lookbehind de la rama 2.
#
# Se repite en lugar de usar un solo límite opcional, así "$1,500-2,000-3,000" se consume
# completo y no deja cola. Solo la familia de espacios en blanco —nunca ``\s``—, para que
# un separador no cruce un salto de línea y pegue dos cifras sin relación.
_RANGE_SEP = rf"{_BLANK}*[-\u2013\u2014]{_BLANK}*"

# --- Number grammar ---------------------------------------------------------
# Grupos de dígitos unidos por cualquier separador de miles, más una fracción opcional de
# UNO o DOS dígitos: "1,250,000.00", "1.234,56", "45.000", "360 000", "1\u2019234.50", "1\u202f234,50",
# y "12.5". La forma agrupada se prueba primero para consumir el número completo y no solo
# su primer grupo.
#
# Se permite un dígito porque "USD 12.5" y "$2.5" son formas normales de tasa y precio
# unitario, y rechazarlas dejaba la cifra visible sin ninguna advertencia. Después del
# separador SIGUE siendo obligatorio al menos un dígito, que es lo que evita que el punto
# final de una oración entre en el tramo ("$5,000." → "$5,000").
#
# ESTA ES LA ÚNICA DEFINICIÓN de "forma de importe". Los barridos de reporte de abajo también
# la usan. Antes cada uno llevaba su propia idea de la forma, y la costura entre las dos
# definiciones produjo un defecto en tres rondas de revisión distintas: una cifra con un
# decimal cayó entre "exactamente dos decimales" y "tres dígitos consecutivos visibles", y
# un entero sin agrupar cayó entre la gramática y una prueba de "agrupado o dos decimales".
# No agregues una segunda.
_NUMBER = rf"(?:\d{{1,3}}(?:{_GROUP_SEP}\d{{3}})+(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)"

# El valor no debe ser el PREFIJO de una cadena numérica más larga: el espejo del
# lookbehind de la rama 2, y lo que hace seguro colocar el importe POR ENCIMA de ``date``.
#
# **Un importe truncado es peor que no tener coincidencia**, porque el token afirma una
# redacción que no ocurrió. "$[AMOUNT_1].2022" y el suizo
# "$[AMOUNT_1]\u2019234.50" parecen enmascarados mientras la mayor parte de la cifra sigue
# en la página, así que el abogado que decide si el documento puede enviarse queda mal
# informado. Nada aquí puede terminar una coincidencia en medio de un número; si la
# gramática no puede consumir la cadena completa, el resultado correcto es que la
# coincidencia entera FALLA y la cifra queda visiblemente sin enmascarar.
#
# Por eso el guard nombra todos los caracteres que la gramática trata como separadores, y
# por eso se compone con los mismos cuerpos de clase. Cualquier análisis más corto al que
# el motor pudiera retroceder termina justo antes de un dígito o antes de separador+dígito,
# así que un guard COMPLETO rechaza cada uno en turno y la coincidencia muere en lugar de
# encogerse. Un guard INCOMPLETO deja que el motor encuentre el análisis truncado, que es
# exactamente como "1" se volvía una coincidencia completa antes de "\u2019234.50".
#
# Tres partes, cada una indispensable:
#   * ``\d`` simple rechaza una cadena de dígitos TRUNCADA. Sin ella, el motor retrocedía
#     ``\d+`` hasta un "1" suelto antes de "3.10.2022" y emitía el valor "1".
#   * ``_PUNCT_CHAIN\d`` rechaza una cadena que continúa con CUALQUIER puntuación — la forma
#     estructural de lo que antes era una lista de separadores. Una cadena de dígitos que
#     sigue más allá de la coincidencia a través de caracteres que la gramática nunca
#     consumió significa que la gramática no entendió el número, sean los que sean: "." y "/"
#     en una fecha, "," dentro de "$1,500-2,000.13.10.2022", los apóstrofes suizos, y también
#     U+066C, una coma de ancho completo o un "|".
#
#     Una CADENA, no un solo carácter. Con un ``_PUNCT`` suelto, el guard se rodeaba
#     duplicando el carácter: "$123..456" enmascaraba "123" y dejaba "..456" junto al token,
#     y lo mismo "$123::456" y "$123/-456". Sin saltos de línea porque ``_PUNCT`` excluye
#     por completo los espacios en blanco.
#
#     El límite ``{1,4}`` aquí es un guard de RETROCESO, no la regla. La regla vive en
#     ``_run_continues`` y vale para una cadena de cualquier longitud: mientras el límite fue
#     el único control, "$123.....456" enmascaraba "123" y dejaba ".....456" junto al token, y
#     "123:::::456 USD" hacía lo mismo desde la izquierda. La regex conserva el caso común y
#     barato y dirige al motor; el código define la semántica.
#   * ``_MIXED_CHAIN\d{3}`` es la misma idea cuando la cadena también contiene espacio
#     horizontal, y conserva el calificador de tres dígitos por la razón por la que el nivel
#     de espacios en blanco siempre lo tuvo: "$1,500 13.10.2022" debe seguir siendo un importe
#     más una fecha, y "13" son dos dígitos antes del ".", así que no califica. "$123. .456" sí.
#   * ``_BLANK\d{3}`` rechaza un grupo de tres separado por espacio que la gramática dejó
#     atrás ("$1234 567", donde la primera parte es demasiado larga para ser un grupo).
#     Exactamente tres dígitos A PROPÓSITO: tres es lo que TIENE un grupo de miles, así que un
#     ``_BLANK\d`` suelto también rechazaría el legítimo "$1,500-2,000 13.10.2022", donde los
#     dígitos después del espacio son una fecha y no una continuación del importe.
#     El costo documentado está en el otro extremo: un espacio seguido de uno o dos dígitos
#     ("$1 23") se lee como un token separado, porque ninguna configuración regional escribe un
#     grupo de miles de dos dígitos, así que enmascarar el "1" deja legible otro token distinto
#     en lugar de la mitad de una cifra.
#   * ``_RANGE_SEP\d`` rechaza una cola de rango NO CONSUMIDA. ``_VALUE`` repite su límite
#     de forma voraz, pero cuando un límite posterior no es aceptable — "$1,500-2.5", donde una
#     fracción de un dígito no es un número aquí — el motor retrocede a un límite anterior y la
#     cola con guion queda atrás, mostrándose como "$[AMOUNT_1]-2.5". El guion no estaba en este
#     guard mientras solo era asunto de ``_VALUE``; ahora que el rango puede fallar a medias, lo
#     que sobra debe invalidar la coincidencia completa. Las formas totalmente consumidas no se
#     ven afectadas: después de "$1,500-2,000" no queda nada, así que no hay guion que detectar.
#
# Solo cuenta un guion SEGUIDO DE DÍGITOS: "$5,000-" y "$1,500-A2" conservan su coincidencia,
# porque un guion suelto no puede ser un límite y no deja ninguna cifra legible.
_PUNCT_CHAIN = rf"{_PUNCT}{{1,4}}"
_MIXED_CHAIN = rf"(?:{_PUNCT}|[{_HGAP_BODY}]){{1,4}}"
_NOT_A_LONGER_RUN = rf"(?!\d|{_PUNCT_CHAIN}\d|{_BLANK}\d{{3}}|{_MIXED_CHAIN}\d{{3}}|{_RANGE_SEP}\d)"

_VALUE = rf"{_NUMBER}(?:{_RANGE_SEP}{_NUMBER})*"

# The match spans marker(s) + number; the emitted entity spans only the ``value``
# group. Two branches need two group names because ``re`` forbids reusing one, and
# a fixed-width lookbehind cannot express the leading markers (they vary from one
# character to four, and ``re`` rejects a variable-width lookbehind).
_AMOUNT = re.compile(
    # 1. Leading marker; a trailing marker may follow and is consumed too — but NOT when
    #    it is followed by a value it could introduce itself. "$1,000 $2,000" used to
    #    swallow the second "$" as the first amount's trailing marker, so the second
    #    figure kept its marker and stayed readable: one token beside one visible amount.
    #    Two figures side by side is ordinary in a table cell or a list.
    #
    #    The lookahead is on branch 1 ONLY, and the asymmetry is deliberate. Here the
    #    value already HAS its marker, so declining the trailing one costs nothing and
    #    leaves it for the next value. On branch 2 the trailing marker is the value's only
    #    marker, and refusing it would leave that value unmasked — "1,000 USD 2,000 USD"
    #    already masks both, because there each marker follows its own value.
    rf"{_LEADING_MARKER}{_GAP}{_SIGN}?(?P<lead>{_VALUE}){_NOT_A_LONGER_RUN}"
    rf"(?:{_GAP}{_TRAILING_MARKER}(?!{_GAP}{_SIGN}?\d))?"
    # 2. No leading marker — then a trailing one is mandatory. The lookbehinds are
    #    the guard's mirror on the left: they keep the span off the TAIL of a larger
    #    number or reference ("2022-360000 pesos" must not become "360000 pesos",
    #    and "500\u2019000 CHF" must not become "500\u2019[AMOUNT_1]"), which is the same
    #    partial-masking defect seen from the other end. Three of them because a
    #    lookbehind must be fixed-width, and because the left side is NOT symmetric
    #    with the guard:
    #      - a digit, "/" or "-", or a tight thousands separator, is rejected
    #        outright: nothing legitimately precedes an amount with one of those;
    #      - ANY punctuation, or a blank, is rejected only after a DIGIT. That
    #        asymmetry is the point, and it is why the left side cannot use ``_PUNCT``
    #        unconditionally: "de 1.500 pesos", "Importe: 3.500,00 pesos" and
    #        "(1,000 USD)" are preceded by a space, a colon and a bracket and must still
    #        match, while "1\u202f2345 USD", "1:234 USD" and "123|456 USD" must not hand
    #        the tail to the trailing marker. It costs a missed mask on the contrived
    #        "5 1.500 pesos", which is the safe direction.
    #    The lookbehinds sit before the optional SIGN, so they judge what precedes the
    #    whole value — "5-1,000 USD" is a reference or a range and still rejected,
    #    while "de -1,000 USD" is a credit and matches.
    rf"|(?<![\d/-])(?<!{_TIGHT_SEP})"
    #    The punctuation chain, spelled out one width at a time because a lookbehind must
    #    be FIXED-width — ``{1,4}`` is rejected there. Without the longer ones,
    #    "123::456 USD" masked "456" and left "123::" readable: the same doubling that
    #    walked past the guard on the right, arriving from the left.
    rf"(?<!\d{_PUNCT})(?<!\d{_PUNCT}{{2}})(?<!\d{_PUNCT}{{3}})(?<!\d{_PUNCT}{{4}})"
    rf"(?<!\d[{_HGAP_BODY}])"
    rf"{_SIGN}?(?P<trail>{_VALUE}){_NOT_A_LONGER_RUN}"
    rf"{_GAP}{_TRAILING_MARKER}"
)

# The value group is whichever branch matched. ``_VALUE`` begins and ends with a
# ``_NUMBER``, which begins and ends with a digit, so the span can never carry
# leading/trailing whitespace, an NBSP or a dangling separator — including the
# spaces allowed around a range separator, which sit strictly between two digits.
_VALUE_GROUPS = ("lead", "trail")


def _amount_values(text: str) -> list[tuple[re.Match[str], str]]:
    """The matches this detector will emit, with the name of each value group.

    The single place where ``_AMOUNT`` output is turned into amounts, so the detector and
    the reporting scan cannot disagree about what was masked. The regex guard runs first —
    it also steers backtracking, which is why it stays — and ``_run_continues`` then drops
    anything it let through: a chain longer than the guard's fixed width, on either side.
    """
    kept: list[tuple[re.Match[str], str]] = []
    for match in _AMOUNT.finditer(text):
        group = next(name for name in _VALUE_GROUPS if match.group(name) is not None)
        start, end = match.span(group)
        if _glued_through_letters(text, start, end):
            continue
        if _run_continues(text, end, 1):
            continue
        # Backwards only for the trailing-marker branch, which is where the regex put its
        # lookbehinds and for the same reason: on the leading branch the value already has
        # its own marker in front of it, so what precedes THAT is another value's business.
        # Applying it to both broke "$1,000 $2,000", where the second amount is preceded by
        # the first one's digits across "$" and a space.
        if group == "trail" and _run_continues(text, start - 1, -1):
            continue
        kept.append((match, group))
    return kept


# --- Shared with the English company roster ----------------------------------
# The roster asks "does this digit-leading brand sit inside an amount?" — `3M, Inc.` is a
# company, `USD 3M` is a figure — and it must ask with THIS vocabulary. Two homegrown
# answers were tried inside the pack and both leaked a confirmed party name: a
# hand-written code list (`Try` upper-cases into `TRY`), then "any three upper-case
# letters", which read the tail of `SELLER` and the words `PAY` and `CEO` as currencies.
#
# The gap allows spaces, tabs, the non-breaking kinds and at most one line break, so an
# aligned table cell and a figure wrapped after its marker both read as amounts.
_MARKER_GAP = r"[ \t\u00a0\u2007\u202f]*\n?[ \t\u00a0\u2007\u202f]*"
CURRENCY_MARKER_BEFORE_RE = re.compile(rf"(?:{_LEADING_MARKER}|{_CURRENCY_WORD}){_MARKER_GAP}\Z")
"""A curated currency marker ending immediately before a position, gap allowed."""

CURRENCY_MARKER_AFTER_RE = re.compile(rf"\A{_MARKER_GAP}(?:{_TRAILING_MARKER})")
"""A curated currency marker starting immediately after a position, gap allowed."""


# --- Unsupported-currency reporting (warning only, never masking) ------------
# This block exists so the product can SAY that it left a figure visible. It is the
# mirror of ``_ISO_CODES`` and the two must never be confused: that list decides what is
# MASKED and stays curated, this decides what is REPORTED and is deliberately structural.
#
# It used to be a second hard-coded list of "real ISO codes we do not support", which had
# the same flaw as the old separator list one level up: anything in neither list slipped
# through silently. ``ZWG`` — a genuine code added in 2024 — and ``XYZ``, which is not a
# currency at all, both produced no mask AND no warning.
#
# So the test is the SHAPE of a currency code: three upper-case letters, letter-bounded,
# that are not one of the supported codes. That covers every code issued from now on and
# every OCR artefact, and it needs no maintenance.
#
# The accepted cost, stated plainly: a genuine three-letter acronym standing next to an
# amount-shaped figure will sometimes warn — "IVA 1,600.00" reports "IVA". The figure IS
# left visible in that case, so the substance of the warning is right even where the
# "currency" diagnosis is loose, and the message says "currency-shaped" rather than
# claiming it is a currency. A spurious ``risky`` warning costs the reader a glance; a
# missing one costs them a leaked figure.
_UNSUPPORTED_CODE = rf"(?!(?:{_ISO_CODES})(?![A-Za-z]))[A-Z]{{3}}(?![A-Za-z])"

# A RESTRICTION of ``_NUMBER``, derived from its own two pieces rather than written out
# again, so it cannot drift from the grammar: the same grouped form, or a bare run WITH a
# fraction. What it drops is the bare ungrouped integer.
#
# That restriction applies to the CODE branches only, and it is there because of a
# measurement rather than a preference. A code-shaped token is three capital letters, and
# "three capitals beside a bare integer" is everywhere in real documents: with the
# unrestricted ``_NUMBER`` here, four of the six contracts in ``docs/examples`` raised a
# spurious ``risky`` warning — SEO in the marketing agreement, HKT in the Hong Kong
# notice, ISR and IVA in the Mexican work order, CAP (the Italian postcode label) in the
# Italian deed — and ``risky`` blocks the strict-mode download, so all four would have
# become undownloadable. Warning fatigue on four documents out of six also destroys the
# true positives, which is the opposite of fail-closed.
#
# The documented cost of the restriction is the other direction: an unsupported currency
# written WITHOUT grouping or decimals ("TRY 5000") is neither masked nor warned. Recorded
# under Known limitations. The SYMBOL branches below keep the unrestricted ``_NUMBER``,
# because a Unicode currency symbol is not ambiguous the way three capitals are.
_AMOUNT_SHAPED_NUMBER = rf"(?:\d{{1,3}}(?:{_GROUP_SEP}\d{{3}})+(?:[.,]\d{{1,2}})?|\d+[.,]\d{{1,2}})"
# The trailing-code branch CONSUMES the number rather than using a lookbehind, which
# ``re`` would reject as variable-width — that is the only way to hold it to the same
# amount-shaped bar as the leading one. Without it "Apartado 500 TOP" and "Solo 10 SOS"
# warned.
# ``_SIGN?`` appears wherever the number does, for the same reason the grammar accepts it:
# a credit or a negative balance is an ordinary figure. Without it "TRY -10,000" was
# neither masked (unsupported code) nor flagged (the reporting pattern did not know signs),
# the last straggler from unifying the shape definition. Only the LEADING forms were
# affected — "-10,000 TRY" already reported, because the trailing branch's lookbehind sits
# in front of the number and a sign is not in the tight-separator set.
_UNSUPPORTED_BESIDE_NUMBER = re.compile(
    rf"(?<![A-Za-z])(?P<lead_code>{_UNSUPPORTED_CODE})"
    rf"{_WARN_GAP}(?={_SIGN}?{_AMOUNT_SHAPED_NUMBER})"
    rf"|(?<![\d{_TIGHT_SEP_BODY}]){_SIGN}?{_AMOUNT_SHAPED_NUMBER}{_WARN_GAP}"
    rf"(?P<trail_code>{_UNSUPPORTED_CODE})"
    rf"|(?P<lead_symbol>[^\s\w]){_WARN_GAP}(?={_SIGN}?{_NUMBER})"
    rf"|(?<=\d){_WARN_GAP}(?P<trail_symbol>[^\s\w])"
)
# Siglas de uso común en documentos mexicanos que tienen forma de código de moneda (tres
# mayúsculas) pero NO lo son. Aparecen junto a cifras (números de oficio, claves, tasas) y
# producían la advertencia contradictoria de "marcador de moneda no soportado: SAT".
_NON_CURRENCY_ACRONYMS = frozenset(
    {
        "SAT", "IVA", "ISR", "IEPS", "RFC", "CURP", "DOF", "UMA", "INPC", "CFF", "CFDI",
        "SHCP", "IMSS", "ISSSTE", "INE", "SEP", "SRE", "STPS", "PGR", "FGR", "SCJN", "TFJA",
        "LFT", "LISR", "LIVA", "RMF", "PRODECON", "AGAFF", "ADSC", "ADR", "AGJ", "AGSC",
        "FIEL", "CIF", "UUID", "SPEI", "CLABE", "NSS", "INFONAVIT", "AFORE", "CNBV",
        "CONDUSEF", "BANXICO", "CFE", "PEMEX", "SEO", "ISN", "ISAI", "PTU", "CCT", "MAT",
        "CAP", "HKT", "NIF", "NIT", "DNI",
    }
)
_CODE_GROUPS = ("lead_code", "trail_code")
_SYMBOL_GROUPS = ("lead_symbol", "trail_symbol")
_LEADING_GROUPS = ("lead_code", "lead_symbol")


def _first_digit(text: str, index: int) -> int:
    """Primer dígito en o después de ``index``, saltando un SIGNO.

    El detector deja el signo fuera del tramo emitido ("$-1,000" enmascara "1,000"), así
    que una sonda de cobertura apuntada al signo nunca caería dentro del tramo enmascarado,
    y un importe con signo que SÍ se enmascaró se reportaría como omisión. El recorrido está
    acotado porque los patrones colocan la sonda como máximo a un carácter de signo antes de
    los dígitos; cualquier cosa más larga significa que la coincidencia no tiene la forma que
    esta función supone.
    """
    limit = min(index + 2, len(text))
    while index < limit and not text[index].isdigit():
        index += 1
    return index


def unsupported_currency_markers(blocks: Iterable[TextBlock]) -> tuple[str, ...]:
    """Marcadores de moneda junto a un número que este detector NO enmascarará.

    El contrato del detector es "un marcador fuera del conjunto soportado significa que la
    cifra queda visible". Ese es el comportamiento correcto —ver ``_ISO_CODES`` para saber
    por qué aceptar cualquier código ISO inventaría importes—, pero el silencio al respecto
    no lo es: la casilla de Configuración solo dice "Enmascarar montos", así que una persona
    que la active para un contrato turco o saudí no obtiene nada enmascarado ni ninguna
    indicación. Esta función permite que la canalización lo advierta.

    Cuentan dos formas, con criterios deliberadamente distintos:

    * un código real ISO 4217 fuera del conjunto soportado, junto a un número con FORMA DE
      IMPORTE (miles agrupados o una fracción de 2 dígitos);
    * cualquier símbolo de moneda Unicode (categoría ``Sc``) fuera del conjunto soportado,
      junto a cualquier número. ``Sc`` es una prueba estructural y no una lista, así que un
      símbolo que este módulo no conoce también se reporta.

    Se omite un marcador cuyo número el detector SÍ enmascaró, para que "10,000 USD" precedido
    por un código no relacionado no reclame una omisión que no ocurrió.

    Devuelve solo los marcadores, sin duplicados y ordenados. **Nunca las cifras**: el mensaje
    que se arma con esto llega a la interfaz y a la bitácora de auditoría, y el texto crudo de
    las entidades no debe salir (ver la regla de aislamiento de datos personales en ``AGENTS.md``).
    """
    found: set[str] = set()
    for block in blocks:
        text = block.text
        masked = [match.span(group) for match, group in _amount_values(text)]
        for match in _UNSUPPORTED_BESIDE_NUMBER.finditer(text):
            group = next(
                (name for name in _UNSUPPORTED_BESIDE_NUMBER.groupindex if match.group(name)),
                None,
            )
            if group is None:
                continue
            marker = match.group(group)
            if group in _CODE_GROUPS and marker in _NON_CURRENCY_ACRONYMS:
                continue
            if group in _SYMBOL_GROUPS:
                if marker in _SUPPORTED_SYMBOLS or unicodedata.category(marker) != "Sc":
                    continue
            # Dónde está el número adyacente, para que una cifra ya enmascarada no
            # se reporte como omisión.
            if group in _LEADING_GROUPS:
                probe = _first_digit(text, match.end())
            elif group == "trail_code":
                # Esta rama consumió el número, así que su propio inicio ES el número —o el
                # SIGNO que está delante de él.
                probe = _first_digit(text, match.start())
            else:
                # Un símbolo al final: el carácter anterior a la coincidencia es el último
                # dígito del número, así que no hay signo que saltar.
                probe = max(match.start() - 1, 0)
            if any(start <= probe < end for start, end in masked):
                continue
            found.add(marker)
    return tuple(sorted(found))


# --- Fail-closed reporting: a marker we DO support, over a figure we did not mask ---
# ``unsupported_currency_markers`` only covers the vocabulary gap. The other half of the
# promise is harder: a SUPPORTED marker beside something amount-shaped that the grammar
# refused for any other reason — a separator it does not know, a malformed range tail, a
# shape nobody has thought of yet. The user then gets no mask AND no warning, which is
# the whole failure family this feature keeps producing.
#
# Expressed as a coverage question rather than a shape guess, which is what makes it
# safe: take the numeric run beside the marker and ask whether every DIGIT in it ended
# up inside some entity. Any entity, not just an amount — that is what keeps
# "$ 01.01.2022-31.12.2022" quiet, where two date spans cover all the digits but neither
# covers the hyphen between them, so a "fully covered span" test would cry wolf.
#
# The SHAPE question is answered by ``_NUMBER`` above; what is left here is a MAGNITUDE
# question. It is the one knob in this module that is a threshold rather than a derived
# property, so be explicit about what it is NOT: it does not decide what a figure looks
# like, only how much of one must be left visible before the document is worth
# interrupting over. Counted across the whole run rather than consecutively — "12.5" has
# no three consecutive digits, and a consecutive count would hide exactly the kind of
# figure blockers 16-17 were about.
#
# At least ``_MIN_VISIBLE_DIGITS`` unmasked digits. Measured need — on
# ``docs/examples/Ita_Contratto_Compravendita_Immobiliare.pdf`` the amounts are all
# masked ("€ 480.000,00" -> "€ [AMOUNT_1]") and the un-thresholded check still warned,
# because the spelled-out form beside them carries a cents tail:
# "(quattrocentoottantamila/00 euro)". Those two digits are not a hidden figure, a
# spelled-out amount is documented out of scope, and the warning BLOCKS the strict-mode
# download — so crying wolf there is expensive. Three is the shortest thousands group
# any locale writes; a 1-2 digit remainder is cents or an ordinal, not a concealed sum.
# The run the reporting scan walks: digits, any punctuation, horizontal whitespace. It
# has to be at least as wide as everything a marker can reach across, or a refused figure
# goes unreported — that is how "USD 123\t456" left "456" both visible and silent until
# the tab joined it. Built from the same ``_PUNCT`` property as the guard, so a character
# that makes the grammar refuse is automatically one the warning can see.
_RUN_CHARS = rf"(?:\d|{_PUNCT}|[{_HGAP_BODY}])"
_MIN_VISIBLE_DIGITS = 3

# La fracción de centavos de un importe escrito con letra ("pesos 00/100 M.N.", "45/100")
# no es una cifra oculta: el importe con letra queda fuera de alcance por diseño. Sin esto,
# "mil pesos 00/100 M.N." reportaba cinco dígitos visibles junto al marcador "pesos" y
# generaba la advertencia "La moneda está cubierta; la cifra no", que contradecía al resto.
_CENTS_FRACTION_RE = re.compile(r"(?<!\d)\d{1,2}\s?/\s?100(?!\d)")

# The scan is driven from the MARKERS, not from the digits, and that is a performance
# property rather than a stylistic one. The previous form was a single pattern whose
# trailing alternative read ``(\d{_RUN_CHARS}*)(?=gap marker)``: on a run of digits with no
# marker anywhere the engine started at every digit, consumed greedily to the end of the
# run and backtracked looking for a marker, which is quadratic. Measured on marker-free
# digit strings: 1,000 digits 0.29s, 2,000 1.42s, 4,000 4.53s, 8,000 16.95s — and *fast*
# whenever a marker was present, so the pathological input was the ordinary one: an OCR
# artefact, a base64 blob, a concatenated account-number column. It ran for every block
# whenever the flag was on, holding the session processing lock.
#
# Markers are sparse, so finding them first and walking the adjacent run in code is linear
# in the block length. Both sides of every marker occurrence are examined: a single
# alternation would let the leading branch claim a position and hide the trailing reading
# of the same token, and "USD" is both.
_MARKER_ANYWHERE = re.compile(
    rf"\b(?:MX|US|R)\$|{_SYMBOL}|(?<![A-Za-z]){_ISO_CODE}|{_CURRENCY_WORD}"
)
# Escapes rather than literal characters: the literals are invisible in a diff and
# ``ruff`` flags them as ambiguous (RUF001). Same set as ``_HGAP_BODY`` — space, NBSP,
# narrow NBSP, thin space, tab — which is what the grammar's gap accepts.
_HGAP_CHARS = frozenset(" \u00a0\u202f\u2009\t")
# The same three signs ``_SIGN`` accepts, as characters rather than a class body.
_SIGN_CHARS = frozenset("-\u2212+")
# Range separators as characters — the three dashes ``_RANGE_SEP`` accepts plus the
# true minus. Escapes for the same reason as the sets above.
_DASH_CHARS = frozenset("-\u2013\u2014\u2212")
_MAX_WARN_GAP = 16
# A figure is bounded; the run must be too. Horizontal space and punctuation are run
# characters, so on a row of repeated amounts the walk from EVERY marker reached the end
# of the block and the scan grew with markers x block length: 100 amounts 0.008s, 200
# 0.033s, 400 0.145s, 800 0.565s even after the coverage test became a binary search.
# 48 characters is far longer than any real figure ("1 234 567 890,00" is 16) and turns
# the scan linear. It can only ever reduce over-reach, which was never wanted.
_MAX_RUN = 48


def _digits_after_chain(text: str, index: int, step: int) -> tuple[str, int]:
    """The connector chain leaving ``index``, and how many digits it leads to.

    Walks from ``index`` in ``step`` across punctuation and horizontal space, stopping at
    the first digit (or at anything that is neither). Returns the chain and the length of
    the digit run it reached — ``("", 0)`` when it reaches no digit.
    """
    chain: list[str] = []
    while 0 <= index < len(text):
        char = text[index]
        if char.isdigit():
            digits = 0
            while 0 <= index < len(text) and text[index].isdigit():
                digits += 1
                index += step
            return "".join(chain), digits
        if char in _HGAP_CHARS or not (char.isspace() or char.isalnum()):
            chain.append(char)
            index += step
            continue
        return "", 0
    return "", 0


# Digits glued to digits through LETTERS, with no space anywhere between them: an OCR
# substitution ("$123O456" — capital O for zero) or a spreadsheet's scientific notation
# ("$1e6"). Both left a token beside a readable remainder and raised no warning.
#
# Deliberately narrow: letters are NOT allowed into ``_digits_after_chain``'s general chain,
# because a chain that may contain both letters and spaces swallows the ordinary
# "$1,000 y $2,000" — the "y" is a conjunction and the second figure is its own amount, not
# a continuation of the first. Requiring the letters to be tight against digits on both
# sides is what separates a mangled number from two numbers in a sentence.
# ``str.isalpha`` rather than ``[A-Za-z]``: the first version of this guard was ASCII-only,
# so a Cyrillic capital O (U+041E) — the OCR substitution most likely to appear in a
# Russian or bilingual scan — walked straight past it, and the amount masked its first
# three digits again, leaving the rest beside the token. The product reads
# multilingual text, so an ASCII letter class cannot be the boundary.
# NO bound on the letter run, and that is the point. A first version stopped after three
# letters, which is the SAME mistake as the {1,4} chain bound one layer down — a limit
# adopted for safety that becomes the semantics — and "$123ABCD456" walked past it to mask
# "123" and leave "ABCD456" beside the token. Twice is enough: the rule is that letters
# tight between digits mean the grammar did not understand the number, however many there
# are. The walk is linear and every character is visited once per match.


def _glued_tight(text: str, index: int, step: int) -> bool:
    """Whether a TIGHT chain containing a letter ties this value to more digits.

    One scanner for every shape of this defect, because it arrived three times in three
    disguises and each narrower fix left the next one open: letters immediately before a
    digit ("$123O456"), letters then an exponent sign ("$1e+6"), and letters mixed with
    punctuation ("$1,23O,456" — an OCR substitution inside a thousands group). The rule is
    the shape of the chain, not its contents: crossing letters, punctuation and signs but
    **never whitespace**, at least one letter, ending on a digit.

    Whitespace is what separates a mangled number from two numbers in a sentence, and it is
    the reason this cannot simply join ``_run_continues``: "$1,000 y $2,000" crosses a
    letter to reach more digits and is two perfectly good amounts.
    """
    letters = 0
    while 0 <= index < len(text):
        char = text[index]
        if char.isdigit():
            return letters > 0
        if char.isspace():
            return False
        if char.isalpha():
            letters += 1
        elif char in _SIGN_CHARS:
            # A sign is only ever the EXPONENT's sign, and that position is
            # direction-dependent: walking right it follows the letters ("1e+6"), walking
            # left it precedes them (the same string seen from the "6"). A sign in the other
            # position introduces a separate token rather than continuing a number —
            # "$1,500-A2" is an amount followed by a reference, and refusing it would lose a
            # legitimate mask while hiding nothing, which an existing test pins.
            if (step > 0 and letters == 0) or (step < 0 and letters > 0):
                return False
        elif char.isalnum() or char in _HGAP_CHARS:
            return False
        index += step
    return False


def _glued_through_letters(text: str, start: int, end: int) -> bool:
    """Whether letters tie this value to more digits on either side."""
    return _glued_tight(text, end, 1) or _glued_tight(text, start - 1, -1)


def _run_continues(text: str, index: int, step: int) -> bool:
    """Whether the digit run at the match boundary carries on past it.

    This is the guard's rule, applied in code so it holds for a chain of ANY length. The
    regex form spelled the chain as ``{1,4}`` — a bound I asked for to keep the engine from
    scanning an arbitrary run, which silently became a limit on the semantics: ``$123.....456``
    masked ``123`` and left ``.....456`` beside the token, and ``123:::::456 USD`` did the
    same from the left. A partial mask is the worst outcome this detector can produce,
    because the token asserts a redaction that did not happen, so the rule has to be about
    the shape of the run rather than about how many characters it took.

    Three thresholds, matching what the regex encoded for good reasons:

    * a chain containing a dash needs ONE digit — that is an unconsumed range tail
      (``$1,500-2.5``), and the leftover bound is a readable figure;
    * a chain containing horizontal space needs THREE — three digits is what a thousands
      group has, and a looser bar would reject the legitimate ``$1,500 13.10.2022``, where
      the digits after the blank are a date rather than a continuation;
    * a chain of punctuation only needs ONE, whatever the punctuation is: a run carrying on
      through characters the grammar never consumed means the grammar did not understand
      the number — a full-width comma, U+066C, a pipe from a PDF table.
    """
    chain, digits = _digits_after_chain(text, index, step)
    if not digits:
        return False
    if any(char in _DASH_CHARS for char in chain):
        return digits >= 1
    if any(char in _HGAP_CHARS for char in chain):
        return digits >= 3
    return bool(chain) and digits >= 1


def _is_run_char(char: str) -> bool:
    """A character the reporting run may cross: digit, punctuation or horizontal space.

    The same property the guard uses — ``_PUNCT`` is "not whitespace, not word", so a
    newline is excluded and a run never spans two lines.
    """
    return char.isdigit() or char in _HGAP_CHARS or not (char.isspace() or char.isalnum())


def _skip_gap(text: str, index: int, step: int) -> int:
    """Step over at most ``_MAX_WARN_GAP`` horizontal-space characters."""
    crossed = 0
    while 0 <= index < len(text) and text[index] in _HGAP_CHARS and crossed < _MAX_WARN_GAP:
        index += step
        crossed += 1
    return index


def _run_bounds(text: str, index: int, step: int) -> tuple[int, int] | None:
    """Bounds of the digit-bearing run reached from ``index`` walking in ``step``.

    Returns ``None`` when there is no digit to anchor on, so a marker with nothing
    numeric beside it is not reported. A leading sign is included on the left because the
    detector keeps the sign outside the masked span.
    """
    start = _skip_gap(text, index, step)
    if not (0 <= start < len(text)):
        return None
    if step > 0 and text[start] in _SIGN_CHARS and start + 1 < len(text):
        start += 1
    if not (0 <= start < len(text)) or not text[start].isdigit():
        return None
    end = start
    crossed = 0
    while crossed < _MAX_RUN:
        nxt = end + step
        if not (0 <= nxt < len(text)) or not _is_run_char(text[nxt]):
            break
        end = nxt
        crossed += 1
    return (start, end + 1) if step > 0 else (end, start + 1)


def _merged(spans: Sequence[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    """Masked spans, sorted and merged, so a coverage test can be a binary search.

    The previous form asked ``any(start <= position < end for ...)`` for every digit of
    every run, which is O(digits x spans) and showed it: a block of repeated "$1,000"
    amounts took 0.044s at 100 amounts, 0.322s at 200 and 2.400s at 400 — eightfold for
    each doubling, under the session processing lock. Currency-dense rows are ordinary in
    an invoice or a schedule of payments.
    """
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _is_covered(merged: tuple[tuple[int, int], ...], position: int) -> bool:
    """Whether ``position`` falls inside one of the merged spans."""
    index = bisect_right(merged, (position, len(merged) and merged[-1][1] + 1)) - 1
    return index >= 0 and merged[index][0] <= position < merged[index][1]


def markers_over_a_visible_figure(
    blocks: Iterable[TextBlock],
    masked_spans: Mapping[str, Sequence[tuple[int, int]]],
) -> tuple[str, ...]:
    """Supported currency markers whose figure came out with a digit still readable.

    ``masked_spans`` maps ``block_id`` to the spans of EVERY entity the pipeline
    resolved, so a date, a contract number or an identifier counts as covered. Three or
    more digits outside all of them, anywhere in a run that a currency marker labels,
    mean the document still shows a figure the user asked to hide. The SHAPE of a figure
    is ``_NUMBER``'s business, not this function's; see ``_MIN_VISIBLE_DIGITS`` for why
    the remaining threshold is a magnitude filter rather than a second shape definition.

    Returns the markers, deduplicated and sorted — never the figures, for the same
    PII-isolation reason as ``unsupported_currency_markers``.
    """
    found: set[str] = set()
    for block in blocks:
        text = block.text
        covered = _merged(
            [
                *masked_spans.get(block.block_id, ()),
                *(m.span() for m in _CENTS_FRACTION_RE.finditer(text)),
            ]
        )
        for match in _MARKER_ANYWHERE.finditer(text):
            marker = match.group()
            # Both readings of the same occurrence: the run after it (marker leads the
            # figure) and the run before it (marker trails the figure).
            for index, step in ((match.end(), 1), (match.start() - 1, -1)):
                bounds = _run_bounds(text, index, step)
                if bounds is None:
                    continue
                run_start, run_end = bounds
                visible = sum(
                    1
                    for position in range(run_start, run_end)
                    if text[position].isdigit() and not _is_covered(covered, position)
                )
                # A run the detector refused BECAUSE letters glue it to more digits reports
                # whatever its length. "$1e6" and "$12O34" leave only one or two digits
                # visible, so the magnitude threshold alone kept them silent — and a
                # spreadsheet's scientific notation or a two-digit OCR fragment beside a
                # supported marker is exactly the case the threshold was never meant to
                # forgive. The shape is the evidence here, not the count.
                glued = _glued_tight(text, run_end, 1) or _glued_tight(text, run_start - 1, -1)
                if visible >= _MIN_VISIBLE_DIGITS or (glued and visible):
                    found.add(marker)
                    break
    return tuple(sorted(found))


_BARE_MONETARY_FIGURE_RE = re.compile(
    r"(?<![\d.,])(?:"
    r"\d{1,3}(?:,\d{3})*\.\d{2}"
    r"|\d{1,3}(?:\.\d{3})*,\d{2}"
    r"|\d{4,}\.\d{2}"
    r")(?!\d|\.\d|[\s\u00a0]*(?:%|por\s+ciento\b))"
)
_NON_AMOUNT_LEFT_RE = re.compile(
    r"(?:art[ií]culo|art\.?|numeral|fracci[oó]n|cl[aá]usula|inciso|secci[oó]n|"
    r"versi[oó]n|factor|inpc|[ií]ndice|tasa|porcentaje)\s*[:.]?\s*\Z",
    re.IGNORECASE,
)
_AMOUNT_CONTEXT_RE = re.compile(
    r"\b(?:total(?:es)?|ingresos?|sueldos?|salarios?|importes?|montos?|subtotales?|"
    r"saldos?|pagos?|percepci[oó]n(?:es)?|deducci[oó]n(?:es)?|precio|impuestos?|"
    r"iva|isr|retenci[oó]n(?:es)?|concepto|base|cuota|tarifa|materia|valor|costo|"
    r"moneda|pesos|mxn|usd|cantidad(?:es)?|devoluci[oó]n(?:es)?|compensaci[oó]n(?:es)?|"
    r"actualizaci[oó]n(?:es)?|recargos?|multas?|inter[eé]s(?:es)?|remanente|acreditable|"
    r"diferencia|pagad[oa]s?)\b",
    re.IGNORECASE,
)


class AmountDetector:
    """Detects currency-marked monetary amounts when ``mask_amounts`` is on."""

    name: str = "amount"
    token_type: TokenType = TokenType.AMOUNT
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        cfg = context.get("config")
        if not (isinstance(cfg, YoltechConfig) and cfg.mask_amounts):
            return []

        entities: list[Entity] = []
        for block in blocks:
            block_entities: list[Entity] = []

            # 1. Currency-marked amounts
            for match, group in _amount_values(block.text):
                start, end = match.span(group)
                block_entities.append(
                    Entity(
                        type=self.token_type,
                        text=match.group(group),
                        span=TextSpan(
                            block_id=block.block_id,
                            start=start,
                            end=end,
                        ),
                        detector=self.name,
                    )
                )

            # 2. Contextual bare amounts (e.g. 67,443.60, 850.25 or 1250.00 in tables or financial context)
            is_table_block = "table" in block.block_id.lower() or "cell" in block.block_id.lower()
            has_amount_context = is_table_block or bool(_AMOUNT_CONTEXT_RE.search(block.text))

            if has_amount_context:
                for match in _BARE_MONETARY_FIGURE_RE.finditer(block.text):
                    m_start, m_end = match.start(), match.end()
                    raw = match.group()
                    if any(
                        e.span.start < m_end and m_start < e.span.end
                        for e in block_entities
                    ):
                        continue
                    has_thousands_sep = ("," in raw and raw[-3] == ".") or ("." in raw[:-3] and raw[-3] == ",")
                    if not has_thousands_sep and _NON_AMOUNT_LEFT_RE.search(
                        block.text[max(0, m_start - 30) : m_start]
                    ):
                        continue
                    block_entities.append(
                        Entity(
                            type=self.token_type,
                            text=raw,
                            span=TextSpan(
                                block_id=block.block_id,
                                start=m_start,
                                end=m_end,
                            ),
                            detector=self.name,
                        )
                    )

            entities.extend(block_entities)
        return entities
    