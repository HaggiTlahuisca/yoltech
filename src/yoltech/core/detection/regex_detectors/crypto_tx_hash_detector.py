# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Crypto transaction hash detector."""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_PREFIXED_TX_RE = re.compile(r"\b0x[0-9a-fA-F]{64}\b")
_BARE_TX_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
_TX_CONTEXT_RE = re.compile(
    r"\b(?:hash|transaction|txid|tx|хэш|хеш|транзакц[\u0430-\u044f\u0451]*)\b",
    re.IGNORECASE,
)


class CryptoTxHashDetector:
    """Detects crypto transaction hashes."""

    name: str = "crypto_tx_hash"
    token_type: TokenType = TokenType.CRYPTO
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for index, block in enumerate(blocks):
            previous_text = blocks[index - 1].text if index > 0 else ""
            block_entities: list[Entity] = []
            prefixed_spans: list[tuple[int, int]] = []
            for match in _PREFIXED_TX_RE.finditer(block.text):
                prefixed_spans.append((match.start(), match.end()))
                block_entities.append(self._entity(block, match))
            if self._has_context(block.text, previous_text):
                for match in _BARE_TX_RE.finditer(block.text):
                    if self._is_inside_prefixed_hash(match.start(), match.end(), prefixed_spans):
                        continue
                    block_entities.append(self._entity(block, match))
            entities.extend(sorted(block_entities, key=lambda entity: entity.span.start))
        return entities

    @staticmethod
    def _has_context(text: str, previous_text: str) -> bool:
        return bool(_TX_CONTEXT_RE.search(text) or _TX_CONTEXT_RE.search(previous_text))

    @staticmethod
    def _is_inside_prefixed_hash(
        start: int,
        end: int,
        prefixed_spans: list[tuple[int, int]],
    ) -> bool:
        return any(
            prefixed_start < end and start < prefixed_end
            for prefixed_start, prefixed_end in prefixed_spans
        )

    def _entity(self, block: TextBlock, match: re.Match[str]) -> Entity:
        raw = match.group(0)
        return Entity(
            type=self.token_type,
            text=raw,
            span=TextSpan(block_id=block.block_id, start=match.start(), end=match.end()),
            detector=self.name,
        )
