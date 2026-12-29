# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Private checksum validators for crypto regex detectors."""

from __future__ import annotations

import hashlib
from typing import Literal

BTC_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
XRP_ALPHABET = "rpshnaf39wBUDNEGHJKLM4PQRST7VWXYZ2bcdeCg65jkm8oFqi1tuvAxyz"

_BECH32_ALPHABET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32_VALUES = {char: index for index, char in enumerate(_BECH32_ALPHABET)}
_BECH32M_CONST = 0x2BC830A3


def base58_decode(value: str, *, alphabet: str = BTC_ALPHABET) -> bytes | None:
    """Decode a base58 string with the supplied alphabet."""

    indexes = {char: index for index, char in enumerate(alphabet)}
    number = 0
    for char in value:
        index = indexes.get(char)
        if index is None:
            return None
        number = number * 58 + index

    decoded = number.to_bytes((number.bit_length() + 7) // 8, byteorder="big") if number else b""
    leading_zeroes = len(value) - len(value.lstrip(alphabet[0]))
    return (b"\0" * leading_zeroes) + decoded


def base58check_decode(value: str, *, alphabet: str = BTC_ALPHABET) -> bytes | None:
    """Decode Base58Check and return the checksum-stripped payload."""

    raw = base58_decode(value, alphabet=alphabet)
    if raw is None or len(raw) < 5:
        return None
    payload, checksum = raw[:-4], raw[-4:]
    expected = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if checksum != expected:
        return None
    return payload


def bech32_verify(value: str) -> Literal["bech32", "bech32m"] | None:
    """Verify a BIP-173/350 bech32 string and return its checksum family."""

    if not value or any(ord(char) < 33 or ord(char) > 126 for char in value):
        return None
    if value.lower() != value and value.upper() != value:
        return None
    value = value.lower()
    if len(value) > 90:
        return None
    separator = value.rfind("1")
    if separator < 1 or separator + 7 > len(value):
        return None
    hrp = value[:separator]
    data = value[separator + 1 :]
    if any(char not in _BECH32_VALUES for char in data):
        return None

    polymod = _bech32_polymod(_bech32_hrp_expand(hrp) + [_BECH32_VALUES[c] for c in data])
    if polymod == 1:
        return "bech32"
    if polymod == _BECH32M_CONST:
        return "bech32m"
    return None


def segwit_decode(value: str) -> tuple[int, bytes] | None:
    """Decode a SegWit address, enforcing BIP-173/350 version rules.

    A checksum-valid bech32 string is not automatically a valid address:
    witness v0 requires the bech32 family and a 20- or 32-byte program,
    v1..v16 require bech32m with a 2..40-byte program.
    """

    family = bech32_verify(value)
    if family is None:
        return None
    value = value.lower()
    data = [_BECH32_VALUES[char] for char in value[value.rfind("1") + 1 : -6]]
    if not data:
        return None
    version, program_5bit = data[0], data[1:]
    program = _convertbits(program_5bit, 5, 8)
    if program is None or not (2 <= len(program) <= 40):
        return None
    if version == 0:
        if family != "bech32" or len(program) not in (20, 32):
            return None
    elif version <= 16:
        if family != "bech32m":
            return None
    else:
        return None
    return version, bytes(program)


def _convertbits(data: list[int], from_bits: int, to_bits: int) -> list[int] | None:
    accumulator = 0
    bits = 0
    result: list[int] = []
    max_value = (1 << to_bits) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            return None
        accumulator = (accumulator << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            result.append((accumulator >> bits) & max_value)
    if bits >= from_bits or ((accumulator << (to_bits - bits)) & max_value):
        return None
    return result


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _bech32_polymod(values: list[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for index, coefficient in enumerate(generator):
            if (top >> index) & 1:
                checksum ^= coefficient
    return checksum
