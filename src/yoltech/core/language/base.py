# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Contratos base de los paquetes de idioma de Yoltech (español de México).

Define los tipos que comparten los paquetes de idioma, los detectores NER y
el resolvedor de tokens: el paquete de idioma (:class:`LanguagePack`), el
resultado del modelo NER (:class:`NERSpan`), el nombre descompuesto
(:class:`PersonName`) y las direcciones detectadas por forma
(:class:`StructuredAddressMatch`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class NERSpan:
    """Entidad reconocida por el modelo NER, con posiciones en el texto original."""

    label: str
    text: str
    start: int
    end: int


class NERModel(Protocol):
    """Modelo que localiza entidades nombradas en un texto."""

    def detect(self, text: str, *, entity_labels: Iterable[str]) -> list[NERSpan]: ...


class NoOpNER:
    """Modelo nulo: se usa cuando el modelo NER no está disponible."""

    def detect(self, text: str, *, entity_labels: Iterable[str]) -> list[NERSpan]:
        del text, entity_labels
        return []


@dataclass(frozen=True)
class PersonName:
    """Nombre descompuesto: primer nombre, segundo nombre y apellidos."""

    surname: str
    given1: str | None = None
    given2: str | None = None


@dataclass(frozen=True)
class StructuredAddressMatch:
    """Dirección postal localizada por su forma (calle, número, colonia)."""

    start: int
    end: int
    text: str


@dataclass(frozen=True, eq=False)
class LanguagePack:
    """Paquete de idioma: modelo NER, diccionarios y detectores asociados."""

    code: str
    name: str
    ner_model_loader: Callable[[], NERModel]
    name_parser: Any
    transliteration: Any = None
    cities_dict: Path | None = None
    regions_dict: Path | None = None
    legal_forms_dict: Path | None = None
    address_markers: tuple[str, ...] = ()
    ui_translations: Any = None
    date_extension: Any = None
    ner_detectors: tuple[Any, ...] = ()
    ner_precedence: Mapping[str, int] = field(default_factory=dict)
    address_ner_filter: Callable[..., bool] | None = None
    structured_address_finder: Callable[[str], Iterable[StructuredAddressMatch]] | None = None
    address_value_labels: tuple[str, ...] = ()
    availability_check: Callable[[], bool] | None = None

    def is_available(self) -> bool:
        """Indica si el modelo NER de este paquete está disponible localmente."""

        if self.availability_check is not None:
            return bool(self.availability_check())
        return False