# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""TokenManager — assigns stable tokens to detected entities (§7)."""

from __future__ import annotations

from yoltech.core.models import Entity, Session, TokenMapping
from yoltech.core.tokens.canonical import normalize_to_canonical_key


class TokenManager:
    """Stateless assigner — all mutable state lives on the Session."""

    def assign(self, entity: Entity, session: Session) -> str:
        key = normalize_to_canonical_key(entity)
        mapping = session.mapping

        if key in mapping.by_key:
            token = mapping.by_key[key]
            surfaces = mapping.by_token[token]
            if entity.text not in surfaces:
                surfaces.append(entity.text)
            self._count(mapping, token, entity.text)
            return token

        mapping.counters[entity.type] = mapping.counters.get(entity.type, 0) + 1
        n = mapping.counters[entity.type]
        token_label = entity.type.label
        det = (entity.detector or "").lower()
        if det == "rfc_mx":
            token_label = "RFC"
        elif det == "curp":
            token_label = "CURP"
        elif det == "clabe":
            token_label = "CLABE"
        elif det == "card":
            token_label = "TARJETA"
        elif "oficio" in det:
            token_label = "OFICIO"
        elif "expediente" in det:
            token_label = "EXPEDIENTE"
        elif "referencia" in det:
            token_label = "REFERENCIA"
        token = f"[{token_label}_{n}]"

        mapping.by_key[key] = token
        mapping.by_token[token] = [entity.text]
        self._count(mapping, token, entity.text)
        return token

    @staticmethod
    def _count(mapping: TokenMapping, token: str, surface: str) -> None:
        """Record one masked occurrence. `by_token` keeps DISTINCT spellings — the
        mapping export and `unmask_token` need that — so the tally lives apart from it."""
        mapping.occurrence_counts.setdefault(token, {})
        counts = mapping.occurrence_counts[token]
        counts[surface] = counts.get(surface, 0) + 1
