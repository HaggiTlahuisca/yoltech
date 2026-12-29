# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Per-type canonical-key normalization — see tech-spec §7."""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache

import dateparser
import phonenumbers

from yoltech.core.language.packs.registry import default_registry
from yoltech.core.models import Entity, TokenType

CanonicalKey = tuple

_LANG_REG = default_registry()
_CRYPTO_BECH32_PREFIX_RE = re.compile(r"^(?:bc1|ltc1)", flags=re.IGNORECASE)
# Hex surfaces (0x-prefixed or bare tx hashes) are case-insensitive; base58
# stays case-significant, so a base58 surface must never fully match this.
_CRYPTO_HEX_RE = re.compile(r"(?:0x)?[0-9a-fA-F]+")
# Whitespace and the Swiss apostrophe inside an amount are thousands separators or
# range padding, never a DECIMAL separator, so removing them cannot change the
# value. NBSP is spelled out alongside ``\s`` for the reader; ``\s`` already covers
# it, U+202F and U+2009 for str patterns (verified, not assumed).
#
# Both apostrophe spellings are stripped for the same reason they are both accepted
# by the detector: "1\u2019234.50" and "1'234.50" are one figure whose spelling was
# decided by a word processor's autocorrect. Keeping them apart would print two
# different tokens for one value and thereby assert that the two amounts differ —
# the defect this key was rewritten to remove, arriving through a different door.
_AMOUNT_NOISE_RE = re.compile(r"[\s\u00a0'\u2019]+")


@lru_cache(maxsize=4)
def _legal_forms(lang_code: str) -> tuple[str, ...]:
    pack = _LANG_REG.for_code(lang_code)
    if pack is None or pack.legal_forms_dict is None:
        return ()
    return tuple(json.loads(pack.legal_forms_dict.read_text(encoding="utf-8"))["forms"])


def _strip_quotes(text: str) -> str:
    return re.sub(r'["«»""„]', "", text).strip()


def _strip_legal_form(text: str, lang_code: str) -> str:
    forms = _legal_forms(lang_code)
    stripped = text
    for form in sorted(forms, key=len, reverse=True):
        form_pattern = re.escape(form.rstrip("."))
        stripped = re.sub(
            rf"(?<!\w){form_pattern}\.?(?!\w)",
            "",
            stripped,
            flags=re.IGNORECASE,
        )
    return re.sub(r"\s+", " ", stripped).strip(" \t\n\r,")


@lru_cache(maxsize=1)
def _date_parse_languages() -> tuple[str, ...]:
    languages = ["es"]
    for pack in _LANG_REG.all_packs():
        extension = pack.date_extension
        if extension is not None:
            languages.extend(extension.parse_languages)
    return tuple(dict.fromkeys(languages))


def _entity_language(entity: Entity) -> str | None:
    if entity.language:
        return entity.language
    return "es"


def _fold(text: str) -> str:
    """Minúsculas sin acentos ni espacios repetidos, para unificar ``JOSÉ`` y ``jose``."""
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", without_marks).strip().lower()


def normalize_to_canonical_key(entity: Entity) -> CanonicalKey:
    if entity.type == TokenType.EMAIL:
        return ("EMAIL", entity.text.lower())

    if entity.type == TokenType.PHONE:
        if entity.normalized_text:
            return ("PHONE", entity.normalized_text)
        try:
            parsed = phonenumbers.parse(entity.text, "MX")
            if phonenumbers.is_possible_number(parsed):
                return (
                    "PHONE",
                    phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164),
                )
        except phonenumbers.NumberParseException:
            pass
        return ("PHONE", "".join(ch for ch in entity.text if ch.isdigit()))

    if entity.type == TokenType.PERSON:
        lang_code = _entity_language(entity)
        if lang_code is None:
            return ("PERSON", entity.text.lower())
        pack = _LANG_REG.for_code(lang_code)
        if pack is None:
            return ("PERSON", entity.text.lower())
        name = pack.name_parser.parse(entity.text)
        # Apellidos compuestos ("García de la Torre") y mayúsculas completas
        # ("GARCÍA DE LA TORRE") deben dar la misma clave.
        surname = _fold(name.surname)
        g1_src = name.given1 or ""
        g2_src = name.given2 or ""
        if pack.transliteration:
            surname = _fold(pack.transliteration.transliterate(surname))
            g1_src = pack.transliteration.transliterate(g1_src) if g1_src else ""
            g2_src = pack.transliteration.transliterate(g2_src) if g2_src else ""
        g1 = _fold(g1_src)[:1] or None
        g2 = _fold(g2_src)[:1] or None
        return ("PERSON", surname, g1, g2)

    if entity.type == TokenType.COMPANY:
        lang_code = _entity_language(entity)
        # An alias carries the identity it is an alias OF and keys on that: an
        # abbreviation the document defines for a company it already named in full is
        # the same party, and printing two tokens asserts there are two. Detectors that
        # leave the field unset are unaffected.
        stripped = _strip_quotes(entity.normalized_text or entity.text)
        if lang_code is None:
            return ("COMPANY", re.sub(r"\s+", " ", stripped).lower().strip())
        pack = _LANG_REG.for_code(lang_code)
        stripped = _strip_legal_form(stripped, lang_code)
        if pack and pack.transliteration:
            stripped = pack.transliteration.transliterate(stripped)
        return ("COMPANY", re.sub(r"\s+", " ", stripped).lower().strip())

    if entity.type == TokenType.ADDRESS:
        normalized = re.sub(r"\s+", " ", entity.text).strip().lower()
        return ("ADDRESS", normalized)

    if entity.type == TokenType.DATE:
        parsed = dateparser.parse(entity.text, languages=list(_date_parse_languages()))
        if parsed is None:
            return ("DATE", entity.text)
        return ("DATE", parsed.date().isoformat())

    if entity.type == TokenType.NUMBER:
        digits = "".join(ch for ch in entity.text if ch.isalnum())
        return ("NUMBER", entity.detector, digits)

    # AMOUNT keys on the exact surface, normalised ONLY by removing whitespace and
    # NBSP. It deliberately does NOT reuse NUMBER's digits-only rule: stripping the
    # separators made "$1.500", "$1,500" and "$15.00" one token, so a redacted
    # damages claim showed the same token three times and asserted that fifteen and
    # fifteen hundred were equal. A redaction tool must not assert an equality it
    # cannot verify, and it left one token mapping to three source surfaces, which
    # no restore can disambiguate.
    #
    # What collapses: the same spelling. "$3,500" and "MXN 3,500" are one token
    # because the currency marker sits outside the span, so both entities carry the
    # text "3,500" — the collapse this feature advertises. Whitespace is safe to
    # normalise away because no locale uses it as a DECIMAL separator, so
    # "1 500 000", "1\u00a0500\u00a0000" and "1500000" agree, as do the spaced and
    # unspaced spellings of one range, and the two apostrophe spellings of the Swiss
    # form.
    #
    # What deliberately does NOT collapse: two locale spellings of the same value.
    # "1.234,56" and "1,234.56" get separate tokens. That is a missed collapse, and
    # it is the right trade — deciding they are equal means guessing which separator
    # is decimal, and the guess is wrong in the other locale: "$1.500" is fifteen
    # hundred in Mexico and one-and-a-half in the US, from identical bytes. A missed
    # equality costs one extra token; a false one corrupts the document.
    if entity.type == TokenType.AMOUNT:
        surface = _AMOUNT_NOISE_RE.sub("", entity.text)
        return ("AMOUNT", entity.detector, surface)

    if entity.type == TokenType.DATA:
        return ("DATA", entity.text.lower())

    if entity.type == TokenType.CRYPTO:
        surface = entity.text
        if _CRYPTO_HEX_RE.fullmatch(surface) or _CRYPTO_BECH32_PREFIX_RE.match(surface):
            surface = surface.lower()
        return ("CRYPTO", surface)

    raise NotImplementedError(f"canonical key not implemented for {entity.type.name}")
