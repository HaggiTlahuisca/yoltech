# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Crypto wallet detector for major address families."""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.detection.regex_detectors.crypto_validation import (
    BTC_ALPHABET,
    XRP_ALPHABET,
    base58_decode,
    base58check_decode,
    segwit_decode,
)
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_BASE58_CHARS = re.escape(BTC_ALPHABET)
_BASE58_RE = re.compile(rf"(?<![{_BASE58_CHARS}])[{_BASE58_CHARS}]{{25,62}}(?![{_BASE58_CHARS}])")
_BECH32_RE = re.compile(
    r"(?<![0-9A-Za-z])(?:bc|ltc)1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{11,87}(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_ETH_RE = re.compile(r"\b0x[0-9a-fA-F]{40}\b")

_SOLANA_CONTEXT_RE = re.compile(
    r"\b(?:solana|wallet|address|sol|кошел[\u0430-\u044f\u0451]*|"
    r"адрес[\u0430-\u044f\u0451]*)\b",
    re.IGNORECASE,
)
_ADDRESS_VERSIONS = frozenset({0x00, 0x05, 0x41, 0x30, 0x32, 0x1E, 0x16})


class CryptoWalletDetector:
    """Detects public crypto wallet addresses."""

    name: str = "crypto_wallet"
    token_type: TokenType = TokenType.CRYPTO
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for index, block in enumerate(blocks):
            previous_text = blocks[index - 1].text if index > 0 else ""
            block_entities = [
                *self._detect_eth(block),
                *self._detect_bech32(block),
                *self._detect_base58(block, previous_text),
            ]
            entities.extend(sorted(block_entities, key=lambda entity: entity.span.start))
        return entities

    def _detect_eth(self, block: TextBlock) -> list[Entity]:
        return [self._entity(block, match) for match in _ETH_RE.finditer(block.text)]

    def _detect_bech32(self, block: TextBlock) -> list[Entity]:
        entities: list[Entity] = []
        for match in _BECH32_RE.finditer(block.text):
            if segwit_decode(match.group(0)) is None:
                continue
            entities.append(self._entity(block, match))
        return entities

    def _detect_base58(self, block: TextBlock, previous_text: str) -> list[Entity]:
        entities: list[Entity] = []
        for match in _BASE58_RE.finditer(block.text):
            raw = match.group(0)
            if self._is_base58check_wallet(raw) or (
                self._has_solana_context(block.text, previous_text) and self._is_solana_address(raw)
            ):
                entities.append(self._entity(block, match))
        return entities

    @staticmethod
    def _is_base58check_wallet(raw: str) -> bool:
        payload = base58check_decode(raw)
        if payload is not None and len(payload) == 21 and payload[0] in _ADDRESS_VERSIONS:
            return True
        if raw.startswith("r"):
            xrp_payload = base58check_decode(raw, alphabet=XRP_ALPHABET)
            return xrp_payload is not None and len(xrp_payload) == 21 and xrp_payload[0] == 0x00
        return False

    @staticmethod
    def _is_solana_address(raw: str) -> bool:
        if not 32 <= len(raw) <= 44:
            return False
        decoded = base58_decode(raw)
        return decoded is not None and len(decoded) == 32

    @staticmethod
    def _has_solana_context(text: str, previous_text: str) -> bool:
        return bool(_SOLANA_CONTEXT_RE.search(text) or _SOLANA_CONTEXT_RE.search(previous_text))

    def _entity(self, block: TextBlock, match: re.Match[str]) -> Entity:
        raw = match.group(0)
        return Entity(
            type=self.token_type,
            text=raw,
            span=TextSpan(block_id=block.block_id, start=match.start(), end=match.end()),
            detector=self.name,
        )
