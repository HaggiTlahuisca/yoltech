# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Protocolo de detector y DetectorRegistry: ver tech-spec §6."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from yoltech.core.models import (
    YoltechConfig,
    Entity,
    TextBlock,
    TokenType,
)


@runtime_checkable
class Detector(Protocol):
    """Contrato de extensión que debe cumplir todo detector."""

    name: str
    token_type: TokenType
    enabled_by_default: bool
    requires_language: list[str] | None

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]: ...


class DetectorRegistry:
    """Registro en memoria de detectores, indexado por ``Detector.name``.

    El Sprint 1 solo agrega Email y Teléfono mediante :func:`register`. Los
    siguientes sprints agregarán detectores NER (Sprint 2), detectores por regex
    para RFC, CURP, CLABE y otros detectores de candidatos.
    """

    def __init__(self) -> None:
        self._by_name: dict[str, Detector] = {}
        self._enabled: dict[str, bool] = {}

    def register(self, detector: Detector) -> None:
        if detector.name in self._by_name:
            raise ValueError(f"detector {detector.name!r} already registered")
        self._by_name[detector.name] = detector
        self._enabled[detector.name] = detector.enabled_by_default

    def enable(self, name: str) -> None:
        if name not in self._by_name:
            raise KeyError(name)
        self._enabled[name] = True

    def disable(self, name: str) -> None:
        if name not in self._by_name:
            raise KeyError(name)
        self._enabled[name] = False

    def is_enabled(self, name: str) -> bool:
        return self._enabled.get(name, False)

    def all(self) -> list[Detector]:
        return list(self._by_name.values())

    def active(self, config: YoltechConfig) -> list[Detector]:
        del config  # El Sprint 1 aún no filtra según la configuración
        return [d for d in self._by_name.values() if self._enabled[d.name]]
