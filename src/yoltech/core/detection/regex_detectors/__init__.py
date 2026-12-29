# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detectores basados en expresiones regulares para documentos mexicanos.

Sólo se exportan detectores que existen en el repositorio y forman parte del
alcance de español de México. México usa RFC, CURP y CLABE; no se mantienen
categorías bancarias o identificadores de otras jurisdicciones.
"""

from yoltech.core.detection.regex_detectors.amount_detector import AmountDetector
from yoltech.core.detection.regex_detectors.card_detector import CardDetector
from yoltech.core.detection.regex_detectors.clabe_detector import CLABEDetector
from yoltech.core.detection.regex_detectors.crypto_secret_detector import (
    CryptoSecretDetector,
)
from yoltech.core.detection.regex_detectors.crypto_tx_hash_detector import (
    CryptoTxHashDetector,
)
from yoltech.core.detection.regex_detectors.crypto_wallet_detector import (
    CryptoWalletDetector,
)
from yoltech.core.detection.regex_detectors.curp_detector import CURPDetector
from yoltech.core.detection.regex_detectors.date_detector import DateDetector
from yoltech.core.detection.regex_detectors.institution_detector import (
    InstitutionDetector,
)
from yoltech.core.detection.regex_detectors.official_ref_detector import (
    OfficialRefDetector,
)
from yoltech.core.detection.regex_detectors.rfc_mx_detector import RFCMxDetector
from yoltech.core.detection.regex_detectors.url_detector import UrlDetector

__all__ = [
    "AmountDetector",
    "CLABEDetector",
    "CURPDetector",
    "CardDetector",
    "CryptoSecretDetector",
    "CryptoTxHashDetector",
    "CryptoWalletDetector",
    "DateDetector",
    "InstitutionDetector",
    "OfficialRefDetector",
    "RFCMxDetector",
    "UrlDetector",
]
