# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Asistente de versión para plantillas de aplicaciones web y eventos de auditoría."""

from __future__ import annotations

import os

import yoltech


def app_version() -> str:
    packaged_version = os.environ.get("YOLTECH_APP_VERSION", "").strip()
    if packaged_version:
        return packaged_version
    return yoltech.__version__
