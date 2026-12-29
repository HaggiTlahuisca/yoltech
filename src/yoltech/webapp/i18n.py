# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Internacionalización de la webapp. El idioma por defecto es el español."""

from __future__ import annotations

import contextvars
import gettext
from io import BytesIO
from pathlib import Path

_I18N_DIR = Path(__file__).parent / "locales"
_DEFAULT = "es"
_lang_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("lang", default=_DEFAULT)
_cache: dict[str, gettext.NullTranslations] = {}


def _compile_catalog(po: Path) -> gettext.GNUTranslations:
    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    with po.open("rb") as fp:
        catalog = read_po(fp)
    compiled = BytesIO()
    write_mo(compiled, catalog)
    compiled.seek(0)
    return gettext.GNUTranslations(fp=compiled)


def get_catalog(lang: str) -> gettext.NullTranslations:
    if lang in _cache:
        return _cache[lang]
    mo = _I18N_DIR / f"{lang}.mo"
    if mo.exists():
        with mo.open("rb") as fp:
            _cache[lang] = gettext.GNUTranslations(fp=fp)
        return _cache[lang]
    po = _I18N_DIR / f"{lang}.po"
    if not po.exists():
        if lang != _DEFAULT:
            return get_catalog(_DEFAULT)
        _cache[lang] = gettext.NullTranslations()
        return _cache[lang]
    _cache[lang] = _compile_catalog(po)
    return _cache[lang]


def set_lang(lang: str | None) -> None:
    _lang_ctx.set(lang or _DEFAULT)


def current_lang() -> str:
    return _lang_ctx.get()


def t(key: str, **kwargs) -> str:
    cat = get_catalog(_lang_ctx.get())
    translated = cat.gettext(key)
    if kwargs:
        try:
            return translated.format(**kwargs)
        except (KeyError, IndexError):
            pass
    return translated
