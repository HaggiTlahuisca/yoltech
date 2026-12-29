# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Filtro compartido de ruido para el NER en español.

El paquete de idioma español solo incluye detectores simples ``person_es`` / ``company_es``
más la rama es de :class:`AddressDetector`. A diferencia de los detectores en inglés
(``person_en`` / ``company_en``), no tenían listas de exclusión ni heurísticas
estructurales, así que en documentos comerciales reales el modelo NER en español
etiquetaba como PERSON / COMPANY / ADDRESS etiquetas de formularios, encabezados en
MAYÚSCULAS, siglas, códigos de referencia y fragmentos de oración, lo que bajaba la precisión a ~0.4.

Este módulo ofrece :func:`is_spanish_ner_noise`, un predicado determinista que devuelve ``True``
para los tramos que deben DESCARTARSE, además de un par de auxiliares que usan los detectores de
persona y empresa para sus propios requisitos de forma (más estrictos).

Notas de diseño y seguridad de recall:

* La lista de exclusión de etiquetas y términos se compara en forma sin acentos y en minúsculas,
  así que ``Teléfono`` / ``telefono`` / ``TELÉFONO`` se agrupan en una sola clave.
* Intencionalmente **no** existe una regla general de "descartar todo en MAYÚSCULAS": ``BBVA`` es un
  banco real y debe conservarse. Los tokens sueltos en MAYÚSCULAS solo se descartan cuando son una
  etiqueta o término conocido en español (lista de exclusión) o un código o sigla corta; la
  regla de MAYÚSCULAS solo se activa en encabezados de *varias palabras* (``DE SERVICIOS``), algo que
  un nombre o empresa real en español nunca es dentro del texto de cuerpo.
* Cuando no estamos seguros de si una regla descartaría una entidad real, la mantenemos estrecha
  (excluir un término específico) en lugar de ampliar un patrón: un redactor no debe filtrar un
  nombre o empresa real.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from typing import NamedTuple

from yoltech.core.language.base import StructuredAddressMatch

# Etiquetas de campos de formulario y términos genéricos de negocio y contratos. Se guardan sin
# acentos y en minúsculas (ver _normalize). Un tramo cuya forma normalizada coincida con alguno de
# estos es una etiqueta, rol o encabezado, nunca un PERSON/COMPANY/ADDRESS real.
_LABEL_TERMS: frozenset[str] = frozenset(
    {
        # etiquetas de campos de contacto e identidad
        "telefono",
        "telefonos",
        "razon social",
        "correo",
        "correo electronico",
        "email",
        "domicilio",
        "direccion",
        "estado",
        "pais",
        "estado / pais",
        "colonia",
        "ciudad",
        "municipio",
        "delegacion",
        "codigo postal",
        "cp",
        "persona fisica",
        "persona moral",
        "cargo",
        "especialidad",
        "moneda",
        # etiquetas de campos de dinero y contabilidad
        "monto",
        "monto bruto",
        "monto neto",
        "bruto",
        "neto",
        "importe",
        "subtotal",
        "total",
        "retencion",
        "retenciones",
        "anticipo",
        "pago",
        "pagos",
        "factura",
        "facturas",
        "iva",
        "isr",
        "recibir",
        "bancaria",
        "bancarias",
        # etiquetas de documento y sección, y sustantivos genéricos
        "empresa",
        "legal",
        "servicio",
        "servicios",
        "orden",
        "encargo",
        "firma",
        "firmas",
        "autorizacion",
        "autorizaciones",
        "alcance",
        "datos",
        "condiciones",
        "condicion",
        "economicas",
        "economica",
        "descripcion",
        "observaciones",
        "observacion",
        "centro",
        "documento",
        "documentos",
        "proyecto",
        "proyectos",
        "entregable",
        "entregables",
        "aprobacion",
        "periodo",
        "confidencial",
        "addendum",
        "num",
        "numero",
        "art",
        "articulo",
        "clausula",
        "marco",
        "marco ref",
        # roles y títulos de contrato
        "contratante",
        "contratista",
        "representante legal",
        "directora de marketing",
        "director de marketing",
        "director",
        "directora",
        "gerente",
        "gerente de marketing",
        "responsable",
    }
)

# Marcas de marketing, adtech y herramientas que el modelo en español etiqueta como ORG, pero que
# son productos y no la contraparte. Se mantiene PEQUEÑA y específica (lista de exclusión, no un
# patrón) para que las siglas reales de organizaciones, como BBVA, no se vean afectadas.
_NON_ORG_BRANDS: frozenset[str] = frozenset(
    {
        "linkedin",
        "looker studio",
        "google looker studio",
        "yoast",
        "ga4",
        "gsc",
        "cpc",
        "kw",
        "seo",
        "sem",
        "cms",
        "google analytics",
        "google search console",
        "facebook",
        "instagram",
        "tiktok",
        "youtube",
    }
)

# Países. El modelo en español etiqueta un país suelto como ORG, y la rama de una sola palabra
# conserva cualquier token único con mayúscula (la regla de BBVA / GreenLeaf), así que
# "MÉXICO" y "ESPAÑA" salían como entidades COMPANY, en casi todas las páginas de un contrato
# mexicano o español, lo que llenaría la salida de nombres de país enmascarados.
#
# Solo lo lee is_country_name, que únicamente llama la ruta COMPANY. No debe entrar en
# is_spanish_ner_noise: ese predicado también se registra como ``address_ner_filter`` del paquete
# (ver pack.py), así que un país ahí también suprimía la entidad ADDRESS. AddressDetector tiene su
# propia política de países (una lista de tokens en RU/EN controlada por ``mask_countries``), a la que
# los nombres en español no llegan, por lo que la opción tampoco podía recuperarlos. Costo medido
# de ese error: recall de ADDRESS en golden_es/Esp_OT-2025-0042 de 0.750 a 0.583.
#
# Es una clase cerrada y estable, a diferencia del vocabulario de encabezados que este módulo se
# niega a enumerar, y la coincidencia se hace sobre el tramo COMPLETO, así que un país dentro de una
# denominación real no se toca: "3M MÉXICO, S.A. de C.V." y "DATOS INDUSTRIALES DE
# MÉXICO, S.A. de C.V." se normalizan a sí mismos, no a "mexico". Eso
# la contención es lo que hace segura esta lista: solo puede descartar un tramo
# que sea únicamente un nombre de país.
_COUNTRY_NAMES: frozenset[str] = frozenset({"mexico"})

# Códigos cortos, monedas y siglas de métricas con las que PERSON falla con más frecuencia.
_CODE_ACRONYMS: frozenset[str] = frozenset(
    {
        "mxn",
        "usd",
        "eur",
        "ga4",
        "gsc",
        "cpc",
        "cpm",
        "ctr",
        "roi",
        "kw",
        "seo",
        "sem",
        "iva",
        "isr",
        "cfdi",
        "rfc",
        "curp",
        "ot",
        "dm",
        "mkt",
    }
)

# Palabras funcionales y conectores del español. Un tramo que EMPIEZA con una de estas (en forma
# sin mayúsculas) o que se forma solo con ellas más un sustantivo común es un fragmento de oración,
# no una entidad. Se usa como guardia de "palabra funcional inicial" y dentro de la heurística de
# fragmentos de varias palabras.
_FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "de",
        "del",
        "al",
        "a",
        "en",
        "y",
        "o",
        "u",
        "por",
        "para",
        "con",
        "sin",
        "sobre",
        "entre",
        "que",
        "se",
        "su",
        "sus",
        "lo",
        "le",
        "les",
        "una vez",
        "vez",
    }
)

# Formas de código de referencia que manejan otros niveles (número de contrato / identificador legal),
# nunca PERSON/COMPANY/ADDRESS: "OT-2025-0042", "DM-2025-1104", "MKT-SEO-2025".
_REF_CODE_RE = re.compile(r"^[A-Za-z]{1,5}(?:-[A-Za-z0-9]+){1,}$")
_HAS_DIGIT_AND_HYPHEN_RE = re.compile(r"(?=.*\d)(?=.*-)")
_LEADING_ALPHA_THEN_DIGIT_RE = re.compile(r"^[A-Z]{2,}-?\d")

# Separadores basura que el modelo mete dentro de un tramo en diseños tabulares.
_SEPARATORS = ("|", "\u2022", "\u00b7", "\u25aa", "\u2023", "/")

_PHRASE_TRANSLATION = str.maketrans(
    {
        "\u2011": "-",  # guion no separable
        "\u2013": "-",  # guión medio
        "\u2014": "-",  # raya
        "\u2019": "'",  # comilla simple derecha de cierre
    }
)


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    )


def normalize_es(text: str) -> str:
    """Normalización sin acentos, con espacios colapsados y en minúsculas."""
    collapsed = re.sub(r"\s+", " ", text.translate(_PHRASE_TRANSLATION).strip(' \t\n\r.,;:"()'))
    return _strip_accents(collapsed).casefold()


def _alpha_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ]+", text)


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ0-9]+", text)


def is_all_caps_word(token: str) -> bool:
    letters = [ch for ch in token if ch.isalpha()]
    return bool(letters) and all(ch.isupper() for ch in letters)


def is_reference_code(text: str) -> bool:
    """Verdadero para formas de ID / código de referencia que pertenecen a otros niveles del detector.

    Un código de referencia real SIEMPRE lleva un dígito ("OT-2025-0042"). Por eso la rama de forma
    con guion también exige un dígito, para que marcas y apellidos con guion ("Coca-Cola",
    "Rolls-Royce", "Time-Warner", "Ben-Hur") NO se confundan con códigos ni se descarten.
    """
    stripped = text.strip()
    has_digit = any(ch.isdigit() for ch in stripped)
    if has_digit and _REF_CODE_RE.match(stripped):
        return True
    # El lookahead de _HAS_DIGIT_AND_HYPHEN_RE ya garantiza un dígito y un guion.
    if _HAS_DIGIT_AND_HYPHEN_RE.search(stripped):
        return True
    if _LEADING_ALPHA_THEN_DIGIT_RE.match(stripped):
        return True
    return False


def is_short_acronym(text: str) -> bool:
    """Short all-caps / alphanumeric code tokens (MXN, GA4, GSC, KW, CPC, ...).

    Used by PERSON (broad). COMPANY does NOT call this directly so that real org
    acronyms (BBVA) are preserved; COMPANY relies on the brand/term stop-lists.
    """
    normalized = normalize_es(text)
    if normalized in _CODE_ACRONYMS:
        return True
    tokens = _word_tokens(text.strip())
    if len(tokens) != 1:
        return False
    token = tokens[0]
    if len(token) > 4:
        return False
    # Todo en mayúsculas (ORDEN lo maneja la lista de exclusión) o código alfanumérico como GA4/KW1.
    if is_all_caps_word(token) and any(ch.isdigit() for ch in token):
        return True
    if len(token) <= 4 and is_all_caps_word(token) and not token.isalpha():
        return True
    return False


def is_fragment(text: str) -> bool:
    """Verdadero para fragmentos de oración y basura de separadores; nunca una entidad limpia."""
    stripped = text.strip()
    if not stripped:
        return True
    if any(sep in stripped for sep in _SEPARATORS):
        # "/" solo se permite dentro de una etiqueta limpia de dos tokens como "Estado / País";
        # esas ya las atrapa la lista de exclusión de etiquetas. Aquí, cualquier separador en un
        # tramo NER significa que cruzó un límite de diseño.
        return True
    words = _word_tokens(stripped)
    if not words:
        return True
    lowered = [w.casefold() for w in words]
    # Palabra funcional inicial -> "el contrato", "del Entregable", "la factura ...".
    # PERO un artículo inicial en español también es el primer token de nombres propios legítimos
    # que empiezan con un homógrafo de artículo: "Los Angeles",
    # "El Paso", "Del Mar", y las más largas "Las Palmas de Gran Canaria" / "El Puerto
    # de Santa María". En un documento bilingüe en+es, el filtro de ruido en español revisa estos
    # nombres, así que la regla de palabra funcional inicial NO debe tragarlos.
    # _is_article_led_proper_noun conserva los nombres propios que empiezan con artículo (>= 2 tokens
    # en mayúscula, conectores internos permitidos, sin tokens de etiqueta) y deja pasar la prosa.
    if lowered[0] in _FUNCTION_WORDS and not _is_article_led_proper_noun(words):
        return True
    # Tramos largos o con forma de oración.
    if len(words) > 6 or len(stripped) > 50:
        return True
    # Un tramo de varias palabras todo en minúsculas es prosa, no un nombre ("tráfico orgánico").
    if all(w.islower() for w in words):
        return True
    return False


# Conectores en minúsculas permitidos DENTRO de un nombre propio que empieza con artículo
# ("Las Palmas de Gran Canaria", "El Puerto de Santa María"). Se mantienen estrechos.
_PROPER_NOUN_CONNECTIVES: frozenset[str] = frozenset({"de", "del", "la", "las", "el", "los", "y"})


def _is_article_led_proper_noun(words: list[str]) -> bool:
    """Verdadero para un nombre propio que empieza con artículo (lugar / organización).

    Recognises both short homograph place names ("Los Angeles", "El Paso",
    "Del Mar") AND longer ones with interior lowercase connectives ("Las Palmas
    de Gran Canaria", "El Puerto de Santa María", "El Corte Inglés España").

    A token is acceptable when it is either Title-Case (capitalized first
    letter) OR a lowercase connective from ``_PROPER_NOUN_CONNECTIVES`` (the
    leading article counts as a connective). The run must have >= 2 capitalized
    tokens, every token alphabetic (no codes like "El 2025"), and contain no
    ``_LABEL_TERMS`` member — so "los derechos patrimoniales de los Entregables
    ..." (lowercase content + label tokens) and "del Entregable" fail and are
    correctly treated as prose.
    """
    if len(words) < 2:
        return False
    capitalized = 0
    for word in words:
        if not word.isalpha():
            return False
        if normalize_es(word) in _LABEL_TERMS:
            return False
        if word[:1].isupper():
            capitalized += 1
        elif word.casefold() not in _PROPER_NOUN_CONNECTIVES:
            # Token de contenido en minúsculas que no es conector ("derechos") -> prosa.
            return False
    return capitalized >= 2


def is_country_name(text: str) -> bool:
    """Verdadero cuando el tramo es solo un nombre de país.

    Solo para COMPANY. Un país es un lugar, así que lo gestiona el nivel ADDRESS; esto nunca debe
    integrarse en :func:`is_spanish_ner_noise`, que también funciona como ``address_ner_filter`` del
    paquete y suprimiría la entidad ADDRESS también.
    """
    return normalize_es(text.strip()) in _COUNTRY_NAMES


_PUBLIC_ENTITY_KEYWORDS = (
    "servicio de administracion tributaria",
    "secretaria de hacienda",
    "administracion desconcentrada",
    "administracion general",
    "agencia nacional de aduanas",
    "suprema corte de justicia",
    "consejo de la judicatura",
    "tribunal federal",
    "gobierno del estado",
    "fiscalia general",
    "instituto nacional",
    "sat",
    "shcp",
    "anam",
    "scjn",
    "cjf",
    "tfja",
)

_MEXICAN_LOCATIONS = {
    "bahia de banderas",
    "bahía de banderas",
    "valle dorado",
    "tepic",
    "nayarit",
    "jalisco",
    "guadalajara",
    "monterrey",
    "puebla",
    "sinaloa",
    "michoacan",
    "michoacán",
    "chihuahua",
    "guanajuato",
    "queretaro",
    "querétaro",
    "veracruz",
    "yucatan",
    "yucatán",
    "quintana roo",
    "oaxaca",
    "chiapas",
    "baja california",
    "sonora",
    "tamaulipas",
    "nuevo leon",
    "nuevo león",
    "coahuila",
    "durango",
    "zacatecas",
    "san luis potosi",
    "san luis potosí",
    "aguascalientes",
    "colima",
    "hidalgo",
    "morelos",
    "tlaxcala",
    "estado de mexico",
    "estado de méxico",
    "cdmx",
    "ciudad de mexico",
    "ciudad de méxico",
}


_PUBLIC_ENTITY_RE = re.compile(
    r"\b(?:"
    + "|".join(re.escape(kw) for kw in sorted(_PUBLIC_ENTITY_KEYWORDS, key=len, reverse=True))
    + r")\b"
)
_ACRONYM_DOTS_RE = re.compile(r"(?<=\b[a-z])\.(?=[a-z]\b)")
_NORMALIZED_MEXICAN_LOCATIONS = tuple(
    sorted({normalize_es(loc) for loc in _MEXICAN_LOCATIONS}, key=len, reverse=True)
)
_MEXICAN_LOCATIONS_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(loc) for loc in _NORMALIZED_MEXICAN_LOCATIONS) + r")\b"
)


def is_public_entity(text: str) -> bool:
    normalized = normalize_es(text.strip())
    if _PUBLIC_ENTITY_RE.search(normalized):
        return True
    compact = _ACRONYM_DOTS_RE.sub("", normalized)
    return bool(_PUBLIC_ENTITY_RE.search(compact))


def is_mexican_location(text: str) -> bool:
    normalized = normalize_es(text.strip())
    return normalized in _MEXICAN_LOCATIONS or bool(_MEXICAN_LOCATIONS_RE.search(normalized))


def is_spanish_ner_noise(text: str) -> bool:
    """Devuelve ``True`` cuando un tramo NER en español debe DESCARTARSE.

    Cubre, en orden: etiquetas de campos de formulario y términos genéricos de negocio o contrato,
    marcas de marketing que no son organizaciones, códigos de referencia, basura de separadores o
    fragmentos, y encabezados de varias palabras en MAYÚSCULAS. Es deliberadamente conservador con
    los tokens sueltos para que las entidades reales de una palabra (la ciudad ``Madrid``, el banco
    ``BBVA``) sobrevivan.
    """
    stripped = text.strip()
    if not stripped:
        return True

    normalized = normalize_es(stripped)
    if normalized in _LABEL_TERMS or normalized in _NON_ORG_BRANDS or normalized in _CODE_ACRONYMS:
        return True

    # Un nombre de empresa limpio con sufijo de forma jurídica (S.A. de C.V., S.L.,
    # Corp., ...) nunca es ruido aunque sea largo: se exime de las reglas de código /
    # fragment / header rules below so multi-token legal names survive.
    if has_legal_form_suffix(stripped):
        return False

    # Códigos de referencia o identificación: los manejan otros niveles.
    if is_reference_code(stripped):
        return True

    # Basura de separadores o fragmentos (también atrapa la prosa en minúsculas).
    if is_fragment(stripped):
        return True

    # Tramo de varias palabras en MAYÚSCULAS. Las MAYÚSCULAS también son como aparecen los bloques de
    # firma y encabezados de partes con el NOMBRE de la contraparte ("BANCO SANTANDER", "GRUPO BIMBO",
    # "JOSÉ GARCÍA", "INDUSTRIAS PEÑOLES"); ahí es justo donde vive el dato personal, así que solo se
    # descarta si lleva una señal de encabezado o etiqueta (un conector funcional o un token de
    # _LABEL_TERMS). De lo contrario se CONSERVA (nombre o empresa en mayúsculas).
    if _is_all_caps_header(stripped):
        return True

    return False


def _is_all_caps_header(text: str) -> bool:
    """Verdadero para un *encabezado/etiqueta* en MAYÚSCULAS de varias palabras (no un nombre en mayúsculas).

    Solo se activa cuando todos los tokens están en MAYÚSCULAS (o son dígitos) Y el tramo tiene una
    señal de encabezado: un token cuya forma normalizada es una etiqueta o término conocido
    (SERVICIOS, ORDEN, ENCARGO, DATOS, FIRMAS, CONTRATANTE, ALCANCE, CONDICIONES, …), O una línea de
    métrica o código cuyo único contenido alfabético es una sigla de código conocida (p. ej. "KW 1-2%").

    Una partícula funcional en español (DE / DEL / LA / Y) deliberadamente NO es señal de encabezado:
    las partículas son parte normal de nombres y empresas reales ("JUAN DE LA CRUZ", "MARÍA DE LOS
    ÁNGELES", "CAJA DE AHORROS DEL MEDITERRÁNEO", "BANCO DE ESPAÑA"), así que dispararse con una
    partícula filtraría esos nombres de partes y firmantes en mayúsculas. Un NOMBRE en mayúsculas como
    "BANCO SANTANDER" / "JOSÉ GARCÍA" no tiene señal de etiqueta o código, y se conserva.
    """
    words = _word_tokens(text)
    if len(words) < 2 or not all(is_all_caps_word(w) or w.isdigit() for w in words):
        return False
    alpha_words = [w for w in words if not w.isdigit()]
    if any(normalize_es(word) in _LABEL_TERMS for word in words):
        return True
    # Línea de métrica o código: cada token alfabético es una sigla de código conocida ("KW").
    if alpha_words and all(normalize_es(w) in _CODE_ACRONYMS for w in alpha_words):
        return True
    return False


def looks_like_person_name(text: str) -> bool:
    """Una PERSONA debe tener >= 2 tokens alfabéticos con mayúscula inicial y sin dígitos."""
    stripped = text.strip()
    if any(ch.isdigit() for ch in stripped):
        return False
    tokens = _alpha_tokens(stripped)
    capitalized = [t for t in tokens if t[:1].isupper()]
    return len(capitalized) >= 2


def trim_trailing_junk(text: str) -> str:
    """Devuelve la parte inicial limpia de un tramo antes del primer separador.

    ``"Alejandro Ramírez Torres | Período"`` -> ``"Alejandro Ramírez Torres"``.
    Returns the input unchanged when there is no separator.
    """
    cut = len(text)
    for sep in _SEPARATORS:
        idx = text.find(sep)
        if idx != -1:
            cut = min(cut, idx)
    return text[:cut].strip(" \t\n\r.,;:-")


# Formas jurídicas abreviadas. Las variantes más largas van PRIMERO dentro de cada familia para que la
# alternancia no se detenga en el prefijo más corto ("S.A.B. de C.V." no debe coincidir
# como un simple "S.A.").
_LEGAL_FORM_ABBREV = (
    r"S\.?\s*A\.?\s*P\.?\s*I\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*A\.?\s*B\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*O\.?\s*F\.?\s*O\.?\s*M\.?(?:\s+E\.?\s*N\.?\s*R\.?|\s+E\.?\s*R\.?)?|"
    r"S\.?\s*en\s+C\.?\s*S\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*en\s+C\.?\s*A\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*N\.?\s*C\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*de\s*R\.?\s*L\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*A\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*A\.?\s*S\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"S\.?\s*C\.?(?:\s+de\s+C\.?\s*V\.?)?|"
    r"A\.?\s*R\.?"
)

# Formas mexicanas escritas completas. Los sufijos de capital variable,
# promotora de inversión y bursátil se conservan porque aparecen en documentos jurídicos.
_LEGAL_FORM_SPELLED = (
    r"Sociedad\s+en\s+Nombre\s+Colectivo|"
    r"Sociedad\s+en\s+Comandita\s+Simple|"
    r"Sociedad\s+en\s+Comandita\s+por\s+Acciones|"
    r"Sociedad\s+de\s+Responsabilidad\s+Limitada"
    r"(?:\s+de\s+Capital\s+Variable)?|"
    r"Sociedad\s+Anónima(?:\s+Bursátil|\s+Promotora\s+de\s+Inversión)?"
    r"(?:\s+de\s+Capital\s+Variable)?|"
    r"Sociedad\s+Cooperativa(?:\s+de\s+Capital\s+Variable)?|"
    r"Sociedad\s+por\s+Acciones\s+Simplificada(?:\s+de\s+Capital\s+Variable)?|"
    r"Sociedad\s+Civil(?:\s+de\s+Capital\s+Variable)?|"
    r"Asociación\s+Religiosa"
)

_LEGAL_FORM_CORE = rf"{_LEGAL_FORM_SPELLED}|{_LEGAL_FORM_ABBREV}"
_LEGAL_FORM_RE = re.compile(
    rf"(?:^|\s|,)(?:{_LEGAL_FORM_CORE})\.?$",
    re.IGNORECASE,
)


def has_legal_form_suffix(text: str) -> bool:
    """Verdadero cuando el tramo termina en un sufijo de forma jurídica de empresa.

    Reconoce las abreviaturas mexicanas (S.A. de C.V., S.A.B. de C.V.,
    S.A.P.I. de C.V., S.L., S. de R.L., S.C.), sus equivalentes escritos completos
    (Sociedad Anónima de Capital Variable, Sociedad de Responsabilidad
    Limitada, ...).
    """
    return bool(_LEGAL_FORM_RE.search(text.strip().rstrip(".") + "."))


# Todo el tramo es una forma jurídica COMPLETA y nada más ("S.A. de C.V.",
# "SOCIEDAD ANÓNIMA DE CAPITAL VARIABLE", "Corp."). Se deriva de
# _LEGAL_FORM_CORE, igual que _LEGAL_FORM_ENDS_AT_RE, para que la prueba de texto genérico nunca
# se desvíe de las formas que reconoce el resto del módulo. Se toleran la puntuación y las comillas
# alrededor porque el tramo puede venir directamente del NER con ellas incluidas.
_WHOLE_LEGAL_FORM_RE = re.compile(
    rf"\A[\s,.;:\"'«»“”]*(?:{_LEGAL_FORM_CORE})"
    r"\.?[\s,.;:\"'«»“”]*\Z",
    re.IGNORECASE,
)

# Las formas jurídicas escritas completas como las SECUENCIAS de palabras que son, sin acentos. El
# modelo en español no solo emite una forma completa como tramo propio, también emite un
# FRAGMENTO de una ("SOCIEDAD ANÓNIMA DE", "RESPONSABILIDAD LIMITADA", "DE
# CAPITAL", "SOCIEDAD" sola), que _WHOLE_LEGAL_FORM_RE no puede reconocer. Esos
# fragmentos son tramos contiguos de las palabras propias de una forma, así que se prueban como tales.
#
# Esto reemplaza un CONJUNTO plano de cada palabra que aparece en alguna forma jurídica, que
# aceptaba cualquier combinación de ellas en cualquier orden y por eso clasificaba como texto genérico
# denominaciones reales formadas con esas palabras: "INVERSIÓN CAPITAL, S.A."
# y "CAPITAL VARIABLE, S.A. de C.V." se descartaban tanto en el NER como en el respaldo
# estructural, y el nombre de la contraparte se quedaba en el documento.
# "inversion capital" es un par de palabras de forma jurídica, pero no es una SECUENCIA de
# forma jurídica: la única forma que contiene ambas escribe "Inversión DE Capital".
_SPELLED_LEGAL_FORM_SEQUENCES: tuple[tuple[str, ...], ...] = tuple(
    tuple(normalize_es(word) for word in phrase.split())
    for phrase in (
        "Sociedad Anonima",
        "Sociedad Anonima de Capital Variable",
        "Sociedad Anonima Bursatil de Capital Variable",
        "Sociedad Anonima Promotora de Inversion de Capital Variable",
        "Sociedad Anonima Laboral",
        "Sociedad Anonima Unipersonal",
        "Sociedad de Responsabilidad Limitada",
        "Sociedad de Responsabilidad Limitada de Capital Variable",
        "Sociedad de Responsabilidad Limitada Unipersonal",
        "Sociedad Limitada",
        "Sociedad Limitada Unipersonal",
        "Sociedad Limitada Laboral",
        "Sociedad Civil",
        "Sociedad Civil de Capital Variable",
        "Sociedad Cooperativa",
        "Sociedad Cooperativa de Capital Variable",
        "Sociedad en Comandita",
        "Sociedad en Comandita Simple",
        "Sociedad en Comandita por Acciones",
        "Comunidad de Bienes",
    )
)

# Lo que queda de una forma ABREVIADA cuando el modelo la fragmenta. El modelo en español
# divide "S.A. de C.V." y deja la cola como tramo propio; esa cola no es una forma jurídica,
# así que _WHOLE_LEGAL_FORM_RE no puede reconocerla.
#
# Escrito como PATRÓN de las colas reales, y no como "el tramo solo tiene letras sueltas
# y conectores", que es lo que probaba una revisión anterior. Los tokens cortos
# no son evidencia de una forma jurídica: una denominación formada por iniciales se tokeniza
# exactamente igual, así que "A&B, S.A.", "A y B, S.A." y "J.B., S.A." (el NOMBRE junto con
# su sufijo) se leían como texto genérico y los descartaban tanto la ruta NER como el respaldo
# estructural, filtrando la entidad completa.
_ABBREVIATED_FORM_TAIL_RE = re.compile(
    r"\A[\s,.;:\"'«»“”]*(?:de\s+)?(?:C\.?\s*V\.?|R\.?\s*L\.?)[\s,.;:\"'«»“”]*\Z",
    re.IGNORECASE,
)


def _is_spelled_form_fragment(tokens: tuple[str, ...]) -> bool:
    """Verdadero cuando ``tokens`` es una secuencia contigua de alguna forma jurídica escrita completa.

    A ONE-token span is held to a stricter rule: the token must HEAD a form
    ("Sociedad", "Comunidad"), which is the form's category noun and never a name
    on its own. Every later word in a form is an ordinary noun that does head real
    denominations — "Capital", "Civil", "Inversión", "Bienes", "Limitada" — and a
    plain slice test accepts all of them, because a single token is a slice of
    every sequence that contains it. A company literally named "Inversión" was
    then discarded as boilerplate and its name left in the document. One
    ambiguous word needs more legal-form evidence than "occurs inside a form".
    """
    if len(tokens) == 1:
        return any(sequence[0] == tokens[0] for sequence in _SPELLED_LEGAL_FORM_SEQUENCES)
    return any(
        tokens == sequence[start : start + len(tokens)]
        for sequence in _SPELLED_LEGAL_FORM_SEQUENCES
        for start in range(len(sequence) - len(tokens) + 1)
    )


def _is_abbreviated_form_tail(text: str) -> bool:
    """Verdadero cuando ``text`` es la cola suelta de una forma abreviada ("de C.V.")."""
    return _ABBREVIATED_FORM_TAIL_RE.match(text) is not None


def is_pure_legal_form(text: str) -> bool:
    """Verdadero cuando el tramo no lleva ningún nombre distintivo: es solo
    legal-form boilerplate ("S.A. de C.V.", "SOCIEDAD ANÓNIMA DE CAPITAL
    VARIABLE", "SOCIEDAD ANÓNIMA DE", "RESPONSABILIDAD LIMITADA").

    The es model regularly emits such a fragment as its own ORG span next to the
    company core; on its own it is a merge candidate, never a standalone
    company, and masking it produces a meaningless token.

    Every test demands positive evidence that the span IS a form — a whole form, a
    run of a spelled-out one, or a known abbreviated tail. None of them infers it
    from what the span lacks. Two revisions did infer it, and each dropped a real
    company: "any combination of legal-form words" discarded "INVERSIÓN CAPITAL,
    S.A.", and "only short tokens" discarded "A&B, S.A." and "J.B., S.A." — name
    and suffix together, from both the NER path and the structural fallback.
    """
    stripped = text.strip()
    tokens = tuple(normalize_es(token) for token in _word_tokens(stripped))
    if not tokens:
        return False
    if _WHOLE_LEGAL_FORM_RE.match(stripped) or _is_abbreviated_form_tail(stripped):
        return True
    return _is_spelled_form_fragment(tokens)


# El límite final (?!\w) es lo que deja fuera las palabras ordinarias: sin él,
# "Comienza" coincidiría como "Co" y IGNORECASE incluso dejaría que "Salinas" coincida con "S A"
# sin puntos. La forma absorbida debe terminar en un delimitador real o en el fin de línea.
# Una comilla de cierre puede ir entre el nombre y su forma jurídica ("PAK
# DESARROLLOS", SOCIEDAD ANÓNIMA ...), por eso las comillas se aceptan dentro
# de la secuencia de puntuación.
_LEGAL_FORM_AFTER_RE = re.compile(
    rf"[,.\s\"'«»“”\u2018\u2019]{{1,4}}(?:{_LEGAL_FORM_CORE})\.?(?!\w)",
    re.IGNORECASE,
)


def legal_form_right_after(text: str, pos: int) -> int | None:
    """End offset of a legal-form suffix that directly follows ``pos`` in
    ``text`` (across at most 4 chars of ``", ."`` / quote punctuation), else
    None.

    Covers the model splitting "GreenLeaf Organics, S.A. de C.V." into a core
    span with the suffix left behind in the raw text — with or without a
    separate ORG span over it."""
    match = _LEGAL_FORM_AFTER_RE.match(text, pos)
    return match.end() if match else None


class CompanySpanMatch(NamedTuple):
    """A company span located structurally (quotes / legal form), not by NER."""

    text: str
    start: int
    end: int


# Una denominación entre comillas seguida de una forma jurídica es UNA sola empresa, sin importar
# cómo la fragmente el modelo NER: `"GRUPO DE EMPRESARIOS UNIDOS", SOCIEDAD ANÓNIMA DE
# CAPITAL VARIABLE`. Las comillas forman parte del tramo para que el enmascarado no deje una comilla
# de apertura suelta. Anclar tanto en un par de comillas como en una forma jurídica es lo que mantiene
# esto estrecho: una frase ordinaria entre comillas no se reconoce.
#
# La secuencia entre comillas NO tiene un límite superior de longitud, deliberadamente. Antes
# se detenía en 80 caracteres, y las denominaciones mexicanas reales lo superan: `"easyJet OPERACIONES
# INTERNACIONALES DE TRANSPORTE AEREO Y SERVICIOS AUXILIARES DEL CENTRO", S.A. de
# C.V.` tiene 89 caracteres dentro de las comillas, así que este patrón fallaba y entraba el
# recorrido de nombre suelto: empieza después de la comilla de apertura y se detiene en la marca
# en minúsculas, así que `"easyJet ` quedaba en el documento y el tramo llevaba una `"` suelta.
# La longitud nunca fue lo que limitaba este patrón.
#
# Lo que lo limita es la clase de caracteres del nombre, que excluye toda comilla (de APERTURA
# y de CIERRE) y el salto de línea, para que una secuencia no pueda salirse de su propia cadena
# entre comillas ni cruzar una línea. Los abrientes `«` y `“` faltaban en esa clase, y solo se
# listaban los cerrantes `»` y `”`. Una línea de abrientes sin cerrar (ruido de OCR) hacía que
# cada abriente iniciara una secuencia perezosa que podía recorrer a todos los demás, y el paso se
# volvía cuadrático: 400 -> 3200 abrientes costaban 1.5 -> 83 ms, aprox. 4 veces por cada
# duplicación, mientras que la prosa de la misma longitud se mantenía plana. Excluir los abrientes
# conserva las denominaciones válidas de cualquier longitud y elimina el reinicio.
_QUOTED_COMPANY_RE = re.compile(
    r"[\"«“]\s*(?P<name>[^\"«»“”\n]{2,}?)\s*[\"»”]"
    rf"[,.\s]{{0,3}}(?:{_LEGAL_FORM_CORE})\.?(?!\w)",
    re.IGNORECASE,
)


# Respaldo determinista de empresa: un nombre seguido inmediatamente por una forma
# jurídica. El modelo NER en español puede pasar por alto por completo ese nombre
# ("LA COSTEÑA, S.A. de C.V." no produce ningún tramo), y un redactor no debe depender
# del ánimo del modelo para una construcción tan explícita.
#
# La forma jurídica es el ANCLA; luego el nombre crece hacia la izquierda, token por token,
# en Python en lugar de hacerlo con una expresión regular con límite de palabras. Un límite es
# la herramienta equivocada: cualquier tope solo mueve el punto de corte, así que una denominación
# larga se enmascara desde el medio y deja visible el prefijo que la identifica. Caminar a la
# izquierda se detiene en un límite estructural y no tiene largo máximo (ni retroceso por
# cuantificadores anidados).
#
# Se REQUIERE un separador antes de la forma. Sin él, la alternativa "Co" sin punto retrocede
# dentro de una palabra común que termina en esas letras, así que encabezados como "ACUERDO ECONÓMICO"
# ("ECONÓMI" + "CO") se emitían como tramos de empresa de alta precedencia y se enmascaraban.
#
# El separador depende de cómo está escrita la forma, y esto es lo que distingue una
# denominación de una oración SOBRE una forma jurídica:
#
# * una forma ESCRITA COMPLETA necesita una COMA. Una razón social la puntúa ("PAK
#   DESARROLLOS, SOCIEDAD ANÓNIMA DE CAPITAL VARIABLE"; todas las entidades de oro en
#   golden_es están escritas así), mientras que un encabezado definitorio llega a la forma
#   mediante una preposición o un verbo, sin coma alguna: "Ventajas de la
#   Sociedad Anónima", "Definición de Sociedad Anónima", "Crear Sociedad
#   Anónima". Esos se emitían como empresas de precedencia 50 y se enmascaraban.
# * una forma ABREVIADA NO, porque un simple espacio antes es normal
#   ("Construcciones del Norte S.A.", "Innovaciones Tecnologicas Iberia S.L.").
#
# La concesión es deliberada y asimétrica por diseño: una denominación escrita completa sin
# coma ("Constructora del Valle Sociedad de Responsabilidad Limitada") ya no la encuentra ESTE
# paso. No es una pérdida silenciosa: la ruta NER aún reporta ese nombre, y cualquier tramo con
# sufijo de forma jurídica pasa a company_es_legal_form sin importar quién lo haya encontrado.
# Dos alternativas en lugar de un solo patrón con lookbehind: la secuencia de coma es
# "\s*,\s*", así que un lookbehind de ancho fijo no puede expresarla.
_LEGAL_FORM_ANCHOR_RE = re.compile(
    rf"\s*,\s*(?:{_LEGAL_FORM_CORE})\.?(?![\w@])"
    rf"|\s+(?:{_LEGAL_FORM_ABBREV})\.?(?![\w@])",
    re.IGNORECASE,
)

# Partículas de nombres. Sin distinguir mayúsculas: en nombres en MAYÚSCULAS ("GRUPO DE EMPRESARIOS
# UNIDOS", "INDUSTRIAS Y SERVICIOS") aparecen en mayúsculas.
_ES_NAME_PARTICLES: frozenset[str] = frozenset(
    {"de", "del", "y", "e", "la", "las", "el", "los", "&"}
)

# Un prefijo de letras calificado por un número con guion es un identificador, no un nombre: "AB-12",
# "OT-15", "REF-7". Una marca con guion pone palabras a ambos lados ("Coca-Cola") o empieza con el
# dígito ("7-ELEVEN"), por eso los dígitos deben ir en el lado de COLA del guion y el lado de cabeza
# debe ser de letras.
# La clase de guiones se escribe con secuencias de escape: los guiones Unicode se ven igual que un
# guion ASCII en el código (RUF001).
_HYPHENATED_ID_TAIL_RE = re.compile("^[^\\W\\d_]+[-\\u2010-\\u2015]\\d+$", re.UNICODE)

# Una palabra en mayúsculas completas, que sirve para distinguir el primer token de una denominación
# de la misma palabra cuando aparece en prosa corrida.
_ALL_CAPS_WORD_RE = re.compile(r"^[^\Wa-z\d_]{2,}$", re.UNICODE)

# Una marca puede empezar con minúscula y llevar una mayúscula dentro ("easyJet", "iFood", "elDorado",
# "eBay"). Exigir una cabeza en mayúscula detenía el recorrido a la izquierda justo frente al token
# distintivo, el que vale la pena enmascarar. Es estructural, no una lista de marcas: una palabra
# ordinaria en español no tiene mayúscula interior, así que la prosa no puede cumplir esta regla.
_CAMEL_CASE_WORD_RE = re.compile(r"^[^\W\d_][^\W_]*[^\Wa-z\d_]", re.UNICODE)


def _is_name_word(token: str) -> bool:
    """Verdadero cuando ``token`` puede pertenecer a un tramo de nombre de empresa.

    Con mayúscula inicial o empieza con dígito ("3M", "7-ELEVEN", "A&B"; los ampersands pegados
    son parte de la palabra, así que el tramo no puede empezar a la mitad de la marca).

    El recorrido no debe cruzar un token que es de otro nivel. Sea lo que sea ese token (un año,
    un RFC, una CURP, un correo, una CLABE, un teléfono, una tarjeta, una dirección cripto), termina
    dentro del tramo COMPANY, que entonces SE SOLAPA con la entidad de ese nivel; los niveles de
    identificadores tienen mayor precedencia que COMPANY, así que la resolución de conflictos conserva
    los suyos y descarta la empresa por completo, dejando el nombre de la parte en el documento.
    Mientras tanto, ``_drop_contained`` ya descartó el candidato NER correcto y más estrecho, así que
    nada sobrevive para enmascarar el nombre.

    En lugar de probar la pertenencia a los niveles, el tramo declara de forma positiva cómo es un
    token de NOMBRE, lo que los excluye a todos a la vez:

    * escribe algo: al menos una letra. Un número suelto es un año, un número de cláusula, un grupo
      de teléfono o un grupo de tarjeta, nunca un nombre;
    * escribe como máximo DOS dígitos. Una marca usa un dígito como numeral o como sustituto de letra
      y necesita muy pocos ("3M", "4LIFE", "7-ELEVEN", "G4S", "H2O", "WD40"), mientras que un
      identificador CODIFICA datos y siempre lleva más: el RFC "GODE561231GR8" tiene 7, la CURP
      "GODE561231HDFXXX09" 8, una CLABE de 18 dígitos, una tarjeta 16, y una dirección
      cripto aún más;
    * no lleva "@": eso pertenece a un correo y a nada más;
    * no termina en un grupo NUMÉRICO con guion. Un identificador corto de contrato se cuela bajo el
      tope de dígitos ("AB-12" tiene dos), y ``ContractNumberDetector`` lo gestiona con precedencia
      70, así que absorberlo cuesta toda la empresa. Lo que lo separa de una marca con guion es de qué
      lado del guion están los dígitos: un identificador califica un prefijo de letras con un número
      ("AB-12", "OT-15"), mientras que una marca une PALABRAS con guion ("Coca-Cola", "Rolls-Royce")
      o empieza con el dígito ("7-ELEVEN", "3-M").

    Se cuenta la CANTIDAD de dígitos y no su POSICIÓN: "un dígito solo después de un numeral inicial"
    también excluye a todos los niveles, pero cortaba denominaciones reales que empiezan con una marca
    alfanumérica: "M4 SERVICIOS, S.A. de C.V." perdía su primer token, y "G4S MÉXICO, S.A. de C.V.",
    una empresa real, también lo perdería.

    Deliberadamente NO es :func:`is_reference_code`, el predicado de códigos del propio módulo,
    aunque cubre RFC / CURP / CLABE: marca "7-ELEVEN" como código, lo que cortaría una marca real,
    y no detecta un correo en absoluto.
    """
    if not token:
        return False
    if "@" in token:
        return False
    if not any(ch.isalpha() for ch in token):
        return False
    if sum(char.isdigit() for char in token) > 2:
        return False
    if _HYPHENATED_ID_TAIL_RE.search(token):
        return False
    head = token[0]
    if head.isupper() or head.isdigit():
        return True
    # Marca en camelCase ("easyJet", "iFood", "elDorado"): la mayúscula está dentro de la
    # palabra y no en su cabeza, y ese token ES la parte distintiva.
    return _CAMEL_CASE_WORD_RE.match(token) is not None


# Una forma jurídica COMPLETA que termina exactamente donde termina la coincidencia. Esto marca
# la empresa anterior al avanzar hacia la izquierda por una enumeración ("… Iberia S.L. y
# Construcciones del Norte S.A.", "ALFA SERVICIOS, SOCIEDAD CIVIL y BETA
# INDUSTRIAL, S.A. de C.V.").
#
# Se deriva de _LEGAL_FORM_CORE en lugar de un conjunto de palabras finales escrito a mano:
# una lista de cola es inmantenible; dejó pasar en silencio las formas que terminan en "Civil",
# "Simple", "Laboral" y "Acciones", y toda abreviatura sin punto ("SA"). En cambio, la alternancia
# ya describe cada forma que el proyecto reconoce, así que ambas no pueden desfasarse.
#
# Comparar token por token contra _LEGAL_FORM_WORDS tampoco es opción: ese conjunto
# contiene letras sueltas y partículas ("s", "a", "b", "y", "de"), así que puede
# clasificar una cadena completa "S.A. de C.V.", y probar tokens sueltos contra él
# detenía el recorrido en las palabras ordinarias de un nombre, "y" y "B" ("Ruiz y
# Asociados", "A&B"). Comparar la forma completa de una vez evita ambos problemas y
# no necesita excepción para "Capital" / "Variable": solo cierran una forma cuando
# preceden las palabras "Sociedad ... de Capital Variable", así que "Capital Group, S.A."
# no se toca.
#
# El \b inicial es indispensable: sin él, IGNORECASE permite que la alternativa "S A" sin
# puntos coincida con la cola de "MESA", y "Co" con la cola de "ECONÓMICO", lo que
# detendría el recorrido en medio de una palabra común.
_LEGAL_FORM_ENDS_AT_RE = re.compile(
    rf"\b(?:{_LEGAL_FORM_CORE})\.?\Z",
    re.IGNORECASE,
)


def legal_form_ends_at(text: str, pos: int) -> bool:
    """Verdadero cuando una forma jurídica completa de empresa termina exactamente en ``pos``."""
    return _LEGAL_FORM_ENDS_AT_RE.search(text[:pos]) is not None


# Puntuación que termina una cláusula, una etiqueta o una celda de tabla. Un tramo de nombre nunca
# la cruza, así que estos son el borde izquierdo *estructural* del nombre; ver
# _ends_at_structural_boundary.
_NAME_RUN_TERMINATORS = (":", ";", *_SEPARATORS)

# Clasificadores organizacionales genéricos que el español escribe abreviados y que
# abren una denominación: "Cía. Minera del Norte, S.A. de C.V.", "Hnos.
# Rodríguez, S.A.". Lo lee _is_dotted_abbreviation como su *última* prueba, después de
# las estructurales.
#
# Esta no es la clase de lista que cortó nombres reales tres veces en este
# detector. Aquellas eran listas de exclusión de palabras prohibidas dentro de un nombre, así que cada
# entrada mal puesta cortaba una denominación y dejaba visible su palabra identificadora en el
# documento. Esta es una lista de permiso, y sus dos modos de falla son baratos:
# si falta una entrada, el tramo termina un token antes y deja visible un clasificador *genérico*
# ("Cía."), que no identifica a nadie; en cambio, nada identificador necesitará nunca una entrada
# aquí: una abreviatura identificadora es un conjunto de iniciales y lleva puntos internos ("J.B."),
# que la prueba estructural de abajo ya acepta por sí sola.
_ORG_CLASSIFIER_ABBREVIATIONS: frozenset[str] = frozenset(
    {"cia", "hnos", "hnas", "sres", "sras", "sucs", "depto"}
)


def _is_dotted_abbreviation(stripped: str) -> bool:
    """Verdadero cuando ``stripped`` antes de un punto es una abreviatura, no el fin de una oración.

    Token length is NOT the discriminator. It cannot be: "Cía." and "Lima." are
    both four characters, and reading every short dotted token as an
    abreviatura hizo transparente el recorrido frente a los finales de oración. "Hecho en 2025.
    PAK DESARROLLOS, S.A. de C.V." se emitía como un solo tramo, que se solapa con el tramo
    de FECHA de "2025", pierde frente a él por precedencia y dejaba sin enmascarar el nombre de
    la empresa. Lo que se usa en su lugar, en orden:

    * un dígito en cualquier parte descalifica el token de inmediato. Los números no se abrevian,
      así que un punto después de uno cierra una oración, un número de cláusula o un elemento de
      lista ("2025.", "12.03.2025.", "1.", "Artículo 5."). Esta prueba va primero porque una fecha
      numérica trae puntos internos propios y, de lo contrario, pasaría la siguiente;
    * un punto interior marca una abreviatura con puntos o un par de iniciales
      ("S.A.", "C.V.", "J.B."). Ninguna oración termina así;
    * una sola letra es una inicial ("B. Braun México, S.A. de C.V.").
      Una oración tampoco termina en una mayúscula suelta;
    * si nada de lo anterior aplica, el token es una palabra común, que termina una oración
      salvo que sea uno de los pocos clasificadores genéricos que el español abrevia
      (:data:`_ORG_CLASSIFIER_ABBREVIATIONS`).

    Tomar una palabra común como "fin de oración" es la dirección segura: solo puede detener el
    tramo un token antes, mientras que cruzar un límite de oración agranda el tramo sobre una
    entidad vecina y hace que se pierda toda la empresa.
    """
    if any(char.isdigit() for char in stripped):
        return False
    if "." in stripped:
        return True
    if len(stripped) == 1:
        return True
    return normalize_es(stripped) in _ORG_CLASSIFIER_ABBREVIATIONS


def _ends_at_structural_boundary(raw: str, stripped: str) -> bool:
    """Verdadero cuando la puntuación que sigue a ``raw`` cierra el texto anterior.

    ``raw`` is the whitespace-delimited token as written, ``stripped`` its bare
    word. Recognises three boundaries a company name never spans:

    * a label / key-value colon or a clause semicolon ("CONTRATANTE: PAK
      DESARROLLOS, S.A. de C.V.");
    * a table-cell or bullet separator ("|", "•", "/");
    * a sentence-final period — that is, a trailing dot on a token that is not
      itself an abbreviation (:func:`_is_dotted_abbreviation`).

    Note the *comma* is deliberately absent: the mandatory separator between a
    name and its legal form is a comma, and long denominations carry interior
    commas of their own.
    """
    trailing = raw[raw.index(stripped) + len(stripped) :]
    if any(char in trailing for char in _NAME_RUN_TERMINATORS):
        return True
    return "." in trailing and not _is_dotted_abbreviation(stripped)


def _stops_name_run(token: str) -> bool:
    """Verdadero cuando ``token`` no puede pertenecer en absoluto a un tramo de nombre de empresa.

    Solo quedan aquí dos clases léxicas, y ninguna es nombre por definición: una sigla de código
    de moneda o métrica ("MXN", "GA4") y una marca de marketing que no es organización. Todo lo
    demás que termina el recorrido es estructural:
    una forma jurídica completa anterior (:func:`legal_form_ends_at`), puntuación de
    cláusula o etiqueta (:func:`_ends_at_structural_boundary`), un salto de línea, o un
    token que no es una palabra de nombre (prosa en minúsculas).

    Ya no existe, a propósito, ningún vocabulario de encabezados o etiquetas aquí. Una
    lista de exclusión de "palabras de encabezado" no puede funcionar: SERVICIOS, INDUSTRIAS, CENTRO,
    DATOS, MARCO, FIRMA, ALCANCE, LEGAL y PROYECTO son igual de frecuentes como primera
    palabra de una denominación mexicana real ("SERVICIOS BETA, S. de R.L. de C.V.",
    "DATOS INDUSTRIALES DE MÉXICO, S.A. de C.V.", "MARCO LEGAL CONSULTORES,
    S.C.") y de un encabezado de documento, y dentro de una misma línea en MAYÚSCULAS ambos son
    tipográficamente idénticos. Cada intento de enumerarlas cortó nombres reales
    y dejó filtrar la palabra identificadora. La concesión ahora se toma al revés, a propósito:
    un encabezado en la misma línea que la empresa se absorbe en el tramo, lo que
    enmascara de más algunas palabras genéricas. En un redactor, una filtración es
    peor que el ruido.
    """
    normalized = normalize_es(token)
    if not normalized:
        return True
    return normalized in _CODE_ACRONYMS or normalized in _NON_ORG_BRANDS


def _company_name_start(text: str, anchor: int) -> int | None:
    """Desplazamiento más a la izquierda del tramo de nombre que termina en ``anchor``, o None si no existe.

    ``anchor`` es el desplazamiento del separador que precede a la forma jurídica. El
    tramo se cierra solo por estructura: un salto de línea (el ciclo que salta espacios
    no cruza ``\\n``), el fin de una forma jurídica anterior, puntuación de cláusula/etiqueta
    o un token que no puede ser una palabra de nombre.
    """
    cursor = anchor
    start: int | None = None
    while cursor > 0:
        scan = cursor
        while scan > 0 and text[scan - 1] in " \t":
            scan -= 1
        if scan == 0:
            break
        token_end = scan
        token_start = token_end
        while token_start > 0 and text[token_start - 1] not in " \t\n\r":
            token_start -= 1
        raw = text[token_start:token_end]
        stripped = raw.strip("\"'()[]{}\u00ab\u00bb\u201c\u201d\u2018\u2019;:.,")
        if not stripped:
            break
        offset = token_start + raw.index(stripped)
        # La forma jurídica de la empresa anterior, comparada completa ("SOCIEDAD CIVIL
        # y ...", "S.L. y ...", "SA y ..."). Se mide al final de la palabra sola
        # para que una coma final no oculte la última palabra de la forma.
        if legal_form_ends_at(text, offset + len(stripped)):
            break
        if _ends_at_structural_boundary(raw, stripped):
            break
        if _stops_name_run(stripped):
            break
        if normalize_es(stripped) in _ES_NAME_PARTICLES:
            # Una partícula continúa el tramo, pero nunca lo abre.
            cursor = token_start
            continue
        if not _is_name_word(stripped):
            break
        start = offset
        cursor = token_start
    return start


def iter_spanish_company_fallbacks(text: str) -> Iterator[CompanySpanMatch]:
    """Produce tramos COMPANY para secuencias `Nombre(, )FORMA JURÍDICA` encontradas sin NER.

    No depende de la salida del NER, así que una forma jurídica explícita siempre ancla el
    nombre de la empresa, aunque el modelo no devuelva nada para ella.
    """
    seen: set[tuple[int, int]] = set()
    for match in _LEGAL_FORM_ANCHOR_RE.finditer(text):
        # NOTA: a propósito no hay prueba de mayúsculas sobre la forma jurídica. Una revisión
        # anterior omitía una forma escrita en minúsculas, tomada como prosa sobre derecho
        # societario, y eso también quitaba el respaldo de todo documento en español que escribe la
        # forma en texto corrido: "LA COSTEÑA, sociedad anónima de capital variable" no producía
        # nada, y ese nombre es de los casos en que el modelo en español tampoco devuelve tramo, así
        # que la contraparte se filtraba. Las formas jurídicas en minúsculas son tipografía normal del
        # español, no una señal.
        #
        # La prosa genérica sobre derecho societario se separa, en cambio, por la ausencia de un
        # NOMBRE antes de la forma: el recorrido se detiene en prosa en minúsculas ("el
        # régimen de sociedad anónima ..."), los determinantes y cuantificadores se recortan como
        # contexto inicial ("Toda sociedad ...", "La sociedad ..."), y lo que sobra se descarta
        # después con is_pure_legal_form.
        start = _company_name_start(text, match.start())
        if start is None:
            continue
        company = text[start : match.end()].rstrip(",;")
        end = start + len(company)
        if (start, end) in seen:
            continue
        start, company = _trim_company_context_prefix(text, start, company)
        company = company.rstrip(",;")
        end = start + len(company)
        if (start, end) in seen:
            continue
        if is_pure_legal_form(company) or is_spanish_ner_noise(company):
            continue
        seen.add((start, end))
        yield CompanySpanMatch(text=company, start=start, end=end)


# Determinantes del español: artículos, demostrativos, posesivos. Es una clase
# gramatical cerrada, no una lista de palabras que casualmente no son nombres.
# Las preposiciones quedan fuera a propósito: "contrata con Firma Legal Asociados,
# S.C." conserva el sustantivo de rol, porque una preposición puede introducir una
# denominación desnuda tanto como un sustantivo común.
_ES_DETERMINERS: frozenset[str] = frozenset(
    {
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "del",
        "al",
        "su",
        "sus",
        "este",
        "esta",
        "estos",
        "estas",
        "ese",
        "esa",
        "dicho",
        "dicha",
        "dichos",
        "dichas",
        "cada",
        "nuestro",
        "nuestra",
    }
)

# Palabras de clase cerrada que pueden preceder a un nombre de empresa en la prosa corrida y que
# no deben absorberse en el tramo: determinantes, preposiciones y las formas verbales finitas que
# abren una cláusula de contratación en español. Ninguna puede encabezar una denominación,
# así que se descartan sin condición.
#
# Los determinantes se toman de _ES_DETERMINERS por unión y no se vuelven a escribir.
# Se escribieron de nuevo y la copia se desfasó: incluía los artículos pero no los demostrativos
# ni los posesivos, así que "Esta sociedad civil ...", "Dicha sociedad anónima ..." y "Su sociedad de
# responsabilidad limitada ..." conservaban su introductor, nunca se reducían a texto genérico y se
# emitían como empresas de precedencia 50: prosa genérica de derecho societario que se enmascaraba.
#
# A propósito NO es la lista general _LABEL_TERMS, porque muchas de sus entradas ("Servicios",
# "Proyecto", "Centro") son primeras palabras normales de un nombre real de empresa
# ("Servicios Beta, S. de R.L. de C.V.").
_COMPANY_LEADING_FUNCTION_WORDS: frozenset[str] = _ES_DETERMINERS | frozenset(
    {
        "entre",
        "con",
        "por",
        "para",
        "ante",
        "segun",
        "mediante",
        "asimismo",
        "denominada",
        "denominado",
        # Cuantificadores universales y existenciales. Una clase gramatical cerrada, y la que
        # abre una afirmación SOBRE una forma jurídica en lugar de nombrar una empresa:
        # "Toda sociedad de responsabilidad limitada debe inscribirse", "Cualquier sociedad civil
        # puede constituirse ante notario". A diferencia de los determinantes en minúsculas, estas
        # empiezan con mayúscula al inicio de oración, así que el recorrido del nombre las acepta
        # como palabras de nombre y solo este recorte las elimina; después no queda nada más que la
        # forma jurídica y el tramo se descarta.
        "todo",
        "toda",
        "todos",
        "todas",
        "cualquier",
        "cualquiera",
        "ningun",
        "ninguna",
        "cada",
        "alguna",
        "algun",
        "algunas",
        "algunos",
        # Verbos que abren una cláusula de contratación en español y van justo antes
        # de la primera parte ("Firman PAK DESARROLLOS, S.A. de C.V. y …").
        "firman",
        "celebran",
        "celebra",
        "comparecen",
        "comparece",
        "suscriben",
        "suscribe",
        "otorgan",
        "otorga",
        "contratan",
        "contrata",
    }
)

# Sustantivos de rol de parte. A diferencia de las palabras funcionales de arriba, estos son de clase
# abierta y SÍ encabezan denominaciones reales ("FIRMA LEGAL ASOCIADOS, S.C.", "Empresa Naviera
# Elcano, S.A.", "Compañía Cervecera de Canarias, S.A."), así que descartarlos sin condición cortaba el
# nombre y filtraba su primera palabra. Lo que distingue las dos lecturas es la gramática, no la
# palabra: en español, un sustantivo común en esta posición necesita un determinante ("la Empresa X",
# "el Cliente X", "dicha Firma X"), mientras que una denominación se usa desnuda. Ver _preceded_by_determiner.
_COMPANY_LEADING_ROLE_NOUNS: frozenset[str] = frozenset(
    {
        "empresa",
        "compania",
        "cliente",
        "proveedor",
        "contratante",
        "contratista",
        "prestador",
        "firma",
    }
)

_LEADING_COMPANY_TOKEN_RE = re.compile(r"^(?P<token>[^\s]+)\s+")


def _preceded_by_determiner(text: str, pos: int) -> bool:
    """Verdadero cuando la palabra inmediatamente anterior a ``pos`` en ``text`` es un determinante.

    Solo mira dentro de la línea actual: un salto de línea significa que el tramo abre su propio
    bloque, donde nada pudo haberlo introducido.
    """
    scan = pos
    while scan > 0 and text[scan - 1] in " \t":
        scan -= 1
    if scan == 0 or text[scan - 1] in "\n\r":
        return False
    token_start = scan
    while token_start > 0 and text[token_start - 1] not in " \t\n\r":
        token_start -= 1
    return normalize_es(text[token_start:scan]) in _ES_DETERMINERS


def _trim_company_context_prefix(block_text: str, start: int, text: str) -> tuple[int, str]:
    """Quita las palabras de prosa iniciales ("La", "Entre", "Firman") de un tramo de respaldo.

    Un sustantivo de rol de parte ("Empresa", "Cliente", "Firma") solo es prosa cuando un
    determinante lo introduce; solo, es la primera palabra de la denominación y se conserva.

    Una palabra funcional escrita en MAYÚSCULAS tampoco es prosa. Cualquiera de ellas puede
    abrir una denominación registrada ("TODO MODA, S.A. de C.V.", "NUESTRA SEÑORA DEL
    CARMEN, S.A. de C.V.", "CADA DÍA SERVICIOS, S.A. de C.V."), y recortarlas solo por pertenencia
    dejaba esa primera palabra distintiva en el documento. La prosa de derecho societario
    pone esa palabra en mayúscula, como mucho, al inicio de oración ("Toda sociedad de
    responsabilidad limitada debe inscribirse", "Cualquier sociedad civil puede constituirse"),
    nunca en mayúsculas completas, así que la escritura del propio token separa las dos lecturas
    sin una segunda lista de palabras. ``normalize_es`` pasa a minúsculas, por eso la comprobación
    se hace contra el token original.
    """
    trimmed = text
    new_start = start
    while True:
        match = _LEADING_COMPANY_TOKEN_RE.match(trimmed)
        if match is None:
            return new_start, trimmed
        raw = match.group("token")
        token = normalize_es(raw)
        if token in _COMPANY_LEADING_ROLE_NOUNS:
            if not _preceded_by_determiner(block_text, new_start):
                return new_start, trimmed
        elif token not in _COMPANY_LEADING_FUNCTION_WORDS:
            return new_start, trimmed
        elif _ALL_CAPS_WORD_RE.match(raw):
            return new_start, trimmed
        shift = match.end()
        new_start += shift
        trimmed = trimmed[shift:]


_ALL_CAPS_TOKEN_RE = re.compile(r"[A-ZÁÉÍÓÚÜÑ]{2,}$")
_CAPS_PARTICLES: frozenset[str] = frozenset({"de", "del", "y", "e", "la", "las", "el", "los"})
_MAX_LEFT_EXTENSION_TOKENS = 4


def extend_all_caps_company_left(text: str, start: int) -> int:
    """Desplazamiento inicial de la secuencia en MAYÚSCULAS que lleva a un tramo de empresa en ``start``.

    El modelo en español divide los nombres de partes en MAYÚSCULAS ("TIENDAS GLOBALES" -> MISC
    "GLOBALES"), lo que deja en silencio visibles en la salida las palabras que deberían quitarse.
    Solo se aplica a tramos que ya están probados como empresas por su forma jurídica, y solo a
    través de palabras en MAYÚSCULAS (más las partículas del español entre ellas), así que la prosa
    ordinaria con mayúscula inicial antes del tramo nunca se absorbe. Las palabras de etiqueta o marca
    (CONTRATANTE, SERVICIOS, ...) terminan la secuencia: son encabezados, no parte del nombre.
    """
    cursor = start
    tokens_taken = 0
    while tokens_taken < _MAX_LEFT_EXTENSION_TOKENS:
        # Exactamente un espacio entre la palabra anterior y el tramo: una coma,
        # comilla o salto de línea indica otro campo, no el mismo nombre.
        if cursor - 1 < 0 or text[cursor - 1] != " ":
            break
        word_end = cursor - 1
        word_start = word_end
        while word_start > 0 and text[word_start - 1] not in " \t\n\r":
            word_start -= 1
        word = text[word_start:word_end]
        if not word.isalpha() or not _ALL_CAPS_TOKEN_RE.match(word):
            break
        normalized = normalize_es(word)
        if normalized in _LABEL_TERMS or normalized in _NON_ORG_BRANDS:
            break
        if normalized in _CODE_ACRONYMS:
            break
        cursor = word_start
        # Una partícula ("DE", "DEL", "Y") solo continúa la secuencia; nunca la termina,
        # así que no consume el presupuesto de tokens por sí sola.
        if normalized not in _CAPS_PARTICLES:
            tokens_taken += 1
    return cursor


def iter_quoted_company_spans(text: str) -> Iterator[CompanySpanMatch]:
    """Produce tramos COMPANY atómicos para denominaciones entre comillas con forma jurídica.

    El tramo abarca las comillas, la denominación y la forma jurídica como una sola
    unidad, igual que la escritura abreviada ("PAK DESARROLLOS, S.A. de C.V.") ya se
    absorbe en un solo tramo.
    """
    for match in _QUOTED_COMPANY_RE.finditer(text):
        name = match.group("name")
        if not any(ch.isalpha() for ch in name):
            continue
        # Una cadena entre comillas que solo contiene palabras de forma jurídica es texto genérico.
        if is_pure_legal_form(name):
            continue
        yield CompanySpanMatch(text=match.group(0), start=match.start(), end=match.end())


def is_single_word_company(text: str) -> bool:
    """Verdadero para un tramo de empresa de una sola palabra (sin forma jurídica, no es un
    nombre de varias palabras en mayúscula inicial). Replica la guardia de una palabra de company_en."""
    tokens = _word_tokens(text.strip())
    return len(tokens) == 1


# --- Direcciones estructuradas de calles mexicanas / españolas -------------
#
# El modelo en español reconoce una calle solo cuando su NOMBRE es un topónimo que
# conoce: "Av. Insurgentes Sur 1602" sí sale (Insurgentes Sur es una avenida real de
# la Ciudad de México), mientras que "Calle Amapola 347" (una dirección residencial
# perfectamente ordinaria, y en el orden de GreenLeaf, la dirección particular del
# CONTRATISTA) no devuelve nada. Se enmascaraba la dirección de la empresa y no la de
# la persona, lo cual es al revés para una herramienta de privacidad.
#
# Por eso la calle se localiza de forma estructural, como ya lo hace el paquete
# el análisis estructural: una palabra de tipo de vía, un
# nombre y un número. No interviene ninguna lista de ciudades: una calle residencial
# es justo el caso que un gazetteer no cubre.
# Los tipos de vía se separan según cuánto más puede significar la palabra. El primer
# grupo solo introduce una calle, así que un número después es número de casa. El
# segundo grupo son sustantivos comunes ("eje estratégico", "retorno esperado", "paseo
# programado", "circuito cerrado"), y un encabezado como "Eje Estratégico 2025" tiene
# exactamente la forma de una dirección, así que esos necesitan algo más que un número suelto.
# Cubre todos los designadores de calle que declara ``SpanishPack.address_markers``, más los
# mexicanos que esa lista no incluye. ``test_street_types_cover_the_pack_markers`` evita que
# ambas listas se desfasen: la primera versión de este buscador se escribió solo con documentos
# mexicanos y omitió en silencio las formas españolas (``C/``, ``Plaza``, ``Carrer``, ``Ronda``,
# ``Ctra.``), así que una calle desconocida de Madrid no producía nada.
_ES_STREET_TYPE_UNAMBIGUOUS = (
    r"Calle|Avenida|Av\.|Avda\.|Boulevard|Blvd\.?|Bulevar|Calzada|Calz\.|"
    r"Callejón|Callejon|Carretera|Carr\.|Ctra\.|Prolongación|Prolongacion|"
    r"Plaza|Pza\.|Plza\.|Carrer|Ronda|Travesía|Travesia|Glorieta"
)
# "C/" lleva su propio separador, así que España escribe tanto "C/ Mayor 12" como
# "C/Mayor, 12". Exigir espacio después de cada designador eliminaba por completo la forma
# pegada, y una calle desconocida es justo para lo que sirve este buscador.
# Los designadores de palabra conservan el espacio obligatorio: "CalleMayor" no es una dirección.
_ES_STREET_TYPE_SLASH = r"C/"
_ES_STREET_TYPE_AMBIGUOUS = r"Privada|Priv\.|Camino|Paseo|Andador|Circuito|Retorno|Diagonal|Eje"
_ES_STREET_TYPE = f"{_ES_STREET_TYPE_UNAMBIGUOUS}|{_ES_STREET_TYPE_AMBIGUOUS}"
# Un año de cuatro dígitos se lee como número de casa para el patrón. Las direcciones reales sí
# usan esos números ("Av. Insurgentes Sur 2025"), así que solo se rechaza después de un tipo
# ambiguo, y solo cuando nada más marca el tramo como dirección.
_ES_YEAR_LIKE_NUMBER = r"(?:19|20)\d{2}"
# Una palabra dentro del nombre de una calle: con mayúscula inicial, o una de las partículas
# que las unen ("de", "del", "la", "los"), o un número suelto: "Calle 5 de Mayo 123" y
# "Eje 6 Sur 45" son nombres de calle mexicanos ordinarios.
_ES_STREET_WORD = r"(?:[A-ZÁÉÍÓÚÜÑ][\wÁÉÍÓÚÜÑáéíóúüñ'.-]*|de|del|la|las|el|los|y|\d{1,3})"
# Lo que puede seguir al número de casa: la cola de interior / piso / colonia / código postal
# que lleva una dirección mexicana. Cada parte es opcional y, en la práctica, el orden es lo
# bastante libre como para que se busquen como un grupo que se repite.
_ES_ADDRESS_TAIL = (
    r"(?i:(?:\s*,\s*(?:"
    r"(?:Interior|Int\.?|Piso|Depto\.?|Departamento|Local|Oficina|Of\.?)\s*[\w-]{1,12}"
    r"|(?:Colonia|Col\.?)\s+[A-ZÁÉÍÓÚÜÑ][\wÁÉÍÓÚÜÑáéíóúüñ'.-]*(?:\s+[\wÁÉÍÓÚÜÑáéíóúüñ'.-]+){0,3}"
    r"|(?:C\.P\.|CP)\s*\d{5}"
    r")))*"
)
# España escribe "Calle del Pez, 12"; México escribe "Calle Amapola 347". Ambas son comunes,
# así que el separador antes del número acepta coma además de espacio.
_ES_NUMBER_SEPARATOR = r"(?:\s*,\s*|\s+)"
# "347B" es tan común como "347-B" o "347/B": España y México pegan la letra directamente.
# Rechazarlo no solo acortaba el tramo: el lookahead del límite fallaba en toda la alternativa,
# así que no coincidía nada y una dirección que el modelo no conoce quedaba sin enmascarar.
_ES_HOUSE_NUMBER = r"(?:(?:No\.|Núm\.|Num\.|\#)\s*)?\d{1,5}(?:\s?[A-Za-z]\b|[/-][A-Za-z0-9]{1,3})?"
_ES_STREET_NAME = rf"{_ES_STREET_WORD}(?:\s+{_ES_STREET_WORD}){{0,4}}"
_ES_ADDRESS_TAIL_REQUIRED = _ES_ADDRESS_TAIL[:-1] + "+"  # same alternatives, at least one
_ES_STRUCTURED_ADDRESS_RE = re.compile(
    rf"""
    (?<!\w)
    (?P<address>
        # Un tipo de calle inequívoco: cualquier número de casa, cola opcional.
        (?:
            (?i:{_ES_STREET_TYPE_UNAMBIGUOUS})\s+
            {_ES_STREET_NAME}
            {_ES_NUMBER_SEPARATOR}{_ES_HOUSE_NUMBER}
            {_ES_ADDRESS_TAIL}
        )
      |
        # El designador con barra, cuyo separador es la propia barra.
        (?:
            (?i:{_ES_STREET_TYPE_SLASH})\s*
            {_ES_STREET_NAME}
            {_ES_NUMBER_SEPARATOR}{_ES_HOUSE_NUMBER}
            {_ES_ADDRESS_TAIL}
        )
      |
        # Uno ambiguo: o el número no tiene forma de año, o una cola de dirección
        # (Interior / Piso / Colonia / C.P.) demuestra de todos modos que es una dirección.
        (?:
            (?i:{_ES_STREET_TYPE_AMBIGUOUS})\s+
            {_ES_STREET_NAME}
            {_ES_NUMBER_SEPARATOR}(?!{_ES_YEAR_LIKE_NUMBER}(?![\d/-]))
            {_ES_HOUSE_NUMBER}
            {_ES_ADDRESS_TAIL}
        )
      |
        (?:
            (?i:{_ES_STREET_TYPE_AMBIGUOUS})\s+
            {_ES_STREET_NAME}
            {_ES_NUMBER_SEPARATOR}{_ES_HOUSE_NUMBER}
            (?={_ES_ADDRESS_TAIL_REQUIRED})
            {_ES_ADDRESS_TAIL}
        )
    )
    (?=\s|[.,;:)]|$)
    """,
    re.VERBOSE,
)


def iter_spanish_structured_addresses(text: str) -> Iterator[StructuredAddressMatch]:
    """Direcciones de calle localizadas por su forma y no por un nombre de lugar conocido."""
    for match in _ES_STRUCTURED_ADDRESS_RE.finditer(text):
        address = match.group("address").rstrip(".,;:")
        yield StructuredAddressMatch(
            start=match.start("address"),
            end=match.start("address") + len(address),
            text=address,
        )
