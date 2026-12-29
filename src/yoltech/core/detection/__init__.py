# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detection engine — see tech-spec §6."""

from yoltech.core.detection.base import Detector, DetectorRegistry
from yoltech.core.detection.conflict_resolution import resolve_conflicts

__all__ = ["Detector", "DetectorRegistry", "resolve_conflicts"]
