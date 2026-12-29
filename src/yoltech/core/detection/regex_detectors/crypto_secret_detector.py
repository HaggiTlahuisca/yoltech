# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Crypto secret detector for checksummed private-key formats."""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.detection.regex_detectors.crypto_validation import (
    BTC_ALPHABET,
    base58check_decode,
)
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_BASE58_CHARS = re.escape(BTC_ALPHABET)
_WIF_RE = re.compile(rf"(?<![{_BASE58_CHARS}])[{_BASE58_CHARS}]{{50,52}}(?![{_BASE58_CHARS}])")
_XKEY_RE = re.compile(
    rf"(?<![{_BASE58_CHARS}])(?:xprv|xpub)[{_BASE58_CHARS}]{{107}}(?![{_BASE58_CHARS}])"
)
_XKEY_VERSIONS = (bytes.fromhex("0488ade4"), bytes.fromhex("0488b21e"))


class CryptoSecretDetector:
    """Detects checksummed crypto private-key material."""

    name: str = "crypto_secret"
    token_type: TokenType = TokenType.CRYPTO
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for block in blocks:
            block_entities: list[Entity] = []
            for match in _WIF_RE.finditer(block.text):
                if self._is_wif(match.group(0)):
                    block_entities.append(self._entity(block, match))
            for match in _XKEY_RE.finditer(block.text):
                if self._is_extended_key(match.group(0)):
                    block_entities.append(self._entity(block, match))
            entities.extend(sorted(block_entities, key=lambda entity: entity.span.start))
        return entities

    @staticmethod
    def _is_wif(raw: str) -> bool:
        payload = base58check_decode(raw)
        if payload is None or payload[0] != 0x80:
            return False
        # 33 = uncompressed (version + 32-byte key); 34 adds the mandatory
        # compressed-pubkey flag byte, which must be exactly 0x01.
        return len(payload) == 33 or (len(payload) == 34 and payload[-1] == 0x01)

    @staticmethod
    def _is_extended_key(raw: str) -> bool:
        payload = base58check_decode(raw)
        return payload is not None and len(payload) == 78 and payload.startswith(_XKEY_VERSIONS)

    def _entity(self, block: TextBlock, match: re.Match[str]) -> Entity:
        raw = match.group(0)
        return Entity(
            type=self.token_type,
            text=raw,
            span=TextSpan(block_id=block.block_id, start=match.start(), end=match.end()),
            detector=self.name,
        )
