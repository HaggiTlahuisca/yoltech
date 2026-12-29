# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Resolución de conflictos para entidades detectoras superpuestas (§6)."""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from itertools import groupby

from yoltech.core.language.base import LanguagePack
from yoltech.core.models import Entity

_LOG = logging.getLogger(__name__)
_UNKNOWN_DETECTORS_WARNED: set[str] = set()

_CORE_DETECTOR_PRECEDENCE = {
    "manual_override": 1000,
    "card": 100,
    "rfc_mx": 95,
    "curp": 95,
    "clabe": 95,
    "crypto_wallet": 95,
    "crypto_secret": 95,
    "phone": 90,
    "crypto_tx_hash": 85,
    "email": 80,
    "institution": 45,
    "address": 65,
    "amount": 62,
    "date": 60,
    "url": 50,
    "ip": 50,
    "mac": 50,
    "imei": 50,
    "address_ner": 20,
    # Identificadores documentales: ganan a fechas o números genéricos,
    # pero ceden ante RFC, CURP, CLABE y categorías más específicas.
    "oficio": 70,
    "expediente": 70,
    "referencia": 70,
    "documento": 70,
    "juicio": 70,
    "solicitud_devolucion": 70,
    "caso_aclaracion": 70,
    "operacion": 70,
}

_DETECTOR_PRECEDENCE = _CORE_DETECTOR_PRECEDENCE
_DEFAULT_PRECEDENCE_CACHE: dict[str, int] | None = None


def build_precedence(packs: Iterable[LanguagePack]) -> dict[str, int]:
    """Combina la prioridad definida por el núcleo con los nombres de detectores que emiten los paquetes."""

    precedence = dict(_CORE_DETECTOR_PRECEDENCE)
    claimed_by_pack: dict[str, str] = {}
    for pack in packs:
        pack_precedence = dict(pack.ner_precedence)
        core_conflicts = sorted(set(pack_precedence) & set(_CORE_DETECTOR_PRECEDENCE))
        if core_conflicts:
            raise ValueError(
                f"language pack {pack.code!r} redefines core detector precedence: "
                f"{', '.join(core_conflicts)}"
            )
        duplicate_claims = sorted(set(pack_precedence) & set(claimed_by_pack))
        if duplicate_claims:
            first = duplicate_claims[0]
            raise ValueError(
                f"language pack {pack.code!r} redefines detector precedence "
                f"{first!r} already claimed by {claimed_by_pack[first]!r}"
            )
        for name, value in pack_precedence.items():
            claimed_by_pack[name] = pack.code
            precedence[name] = value
    return precedence


def _default_precedence() -> Mapping[str, int]:
    global _DEFAULT_PRECEDENCE_CACHE
    if _DEFAULT_PRECEDENCE_CACHE is None:
        from yoltech.core.language.packs.registry import default_registry

        _DEFAULT_PRECEDENCE_CACHE = build_precedence(default_registry().all_packs())
    return _DEFAULT_PRECEDENCE_CACHE


def resolve_conflicts(entities: list[Entity]) -> list[Entity]:
    """Descarta las entidades que se traslapan y tienen menor prioridad; devuelve resultados en orden de texto.

    El traslape solo es posible dentro de un mismo bloque (``_spans_overlap`` es False
    entre distintos ``block_id``), así que se parte la entrada ordenada por bloque y se
    ejecuta el ciclo de aceptación por bloque. ``itertools.groupby`` sobre la lista
    ya ordenada es exacto porque la clave de orden empieza por ``block_id``. Esto
    mantiene casi lineal el caso común de hojas de cálculo (miles de celdas con una
    sola entidad) sin tocar la semántica de los ganadores; ver ``_resolve_conflicts_reference``.
    """

    accepted: list[Entity] = []
    ordered = sorted(entities, key=lambda e: (e.span.block_id, e.span.start, -e.span.length))
    for _block_id, block_entities in groupby(ordered, key=lambda e: e.span.block_id):
        block_accepted: list[Entity] = []
        for entity in block_entities:
            overlapping = [
                existing for existing in block_accepted if _spans_overlap(entity, existing)
            ]
            if not overlapping:
                block_accepted.append(entity)
                continue

            winner = max([entity, *overlapping], key=_rank)
            if winner is entity:
                block_accepted = [
                    existing for existing in block_accepted if existing not in overlapping
                ]
                block_accepted.append(entity)
        accepted.extend(block_accepted)

    return sorted(accepted, key=lambda e: (e.span.block_id, e.span.start, e.span.end))


def _resolve_conflicts_reference(entities: list[Entity]) -> list[Entity]:
    """Implementación original previa a la partición; referencia para la prueba de propiedad.

    Se conserva de forma permanente y se actualiza junto con cualquier cambio futuro
    de prioridad: la prueba de equivalencia fija ``resolve_conflicts`` a este cuerpo,
    así que un cambio de semántica debe hacerse aquí de forma explícita (plan 011).
    """

    accepted: list[Entity] = []
    for entity in sorted(entities, key=lambda e: (e.span.block_id, e.span.start, -e.span.length)):
        overlapping = [existing for existing in accepted if _spans_overlap(entity, existing)]
        if not overlapping:
            accepted.append(entity)
            continue

        winner = max([entity, *overlapping], key=_rank)
        if winner is entity:
            accepted = [existing for existing in accepted if existing not in overlapping]
            accepted.append(entity)

    return sorted(accepted, key=lambda e: (e.span.block_id, e.span.start, e.span.end))


def _rank(entity: Entity) -> tuple[int, int, int]:
    return (
        _detector_precedence(entity.detector),
        entity.span.length,
        -entity.span.start,
    )


def _detector_precedence(detector: str) -> int:
    precedence = _default_precedence().get(detector)
    if precedence is not None:
        return precedence
    if detector not in _UNKNOWN_DETECTORS_WARNED:
        _UNKNOWN_DETECTORS_WARNED.add(detector)
        _LOG.warning("detector desconocido %r en la resolución de conflictos; se usa prioridad 0", detector)
    return 0


def _spans_overlap(left: Entity, right: Entity) -> bool:
    if left.span.block_id != right.span.block_id:
        return False
    return left.span.start < right.span.end and right.span.start < left.span.end
