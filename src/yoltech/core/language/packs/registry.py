# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""LanguagePackRegistry: búsqueda central de los paquetes activos (§21)."""

from __future__ import annotations

from threading import Lock

from yoltech.core.language.base import LanguagePack
from yoltech.core.language.packs.spanish.pack import SpanishPack
from yoltech.core.models import YoltechConfig

_DEFAULT_REGISTRY: LanguagePackRegistry | None = None
_DEFAULT_REGISTRY_LOCK = Lock()


class LanguagePackRegistry:
    def __init__(self) -> None:
        self._by_code: dict[str, LanguagePack] = {}

    def register(self, pack: LanguagePack) -> None:
        if pack.code in self._by_code:
            raise ValueError(f"language pack {pack.code!r} already registered")
        self._by_code[pack.code] = pack

    def for_code(self, code: str) -> LanguagePack | None:
        return self._by_code.get(code)

    def all_packs(self) -> list[LanguagePack]:
        """Todos los paquetes registrados, sin importar la disponibilidad del modelo.

        A diferencia de :meth:`active`, no filtra por ``is_available()``; sirve para los
        consumidores de metadatos puros de Python (p. ej. las formas regex de ``date_extension``)
        que funcionan sin tener instalado el modelo NER pesado.
        """
        return list(self._by_code.values())

    def active(self, config: YoltechConfig) -> list[LanguagePack]:
        del config  # sprints posteriores filtrarán por config.language_hint
        return [pack for pack in self._by_code.values() if pack.is_available()]


def default_registry() -> LanguagePackRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is not None:
        return _DEFAULT_REGISTRY
    with _DEFAULT_REGISTRY_LOCK:
        if _DEFAULT_REGISTRY is None:
            reg = LanguagePackRegistry()
            reg.register(SpanishPack)
            _DEFAULT_REGISTRY = reg
    assert _DEFAULT_REGISTRY is not None
    return _DEFAULT_REGISTRY
