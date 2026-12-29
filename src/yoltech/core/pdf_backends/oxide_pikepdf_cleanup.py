# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Shared pikepdf cleanup for the experimental Mac lab PDF backend."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any


def apply_pikepdf_cleanup(path: Path) -> dict[str, Any]:
    """Remove non-page-content carriers and atomically rewrite the PDF."""

    pikepdf = importlib.import_module("pikepdf")
    tmp_path = path.with_suffix(path.suffix + ".pikepdf.tmp")
    annotations_removed = 0
    metadata_removed = 0
    docinfo_cleared = False
    acroform_removed = 0
    outlines_removed = 0
    names_removed = 0

    try:
        with pikepdf.open(path) as pdf:
            for page in pdf.pages:
                annotations = page.get("/Annots")
                if annotations is not None:
                    try:
                        annotations_removed += len(annotations)
                    except TypeError:
                        annotations_removed += 1
                    del page["/Annots"]
                if page.get("/AA") is not None:
                    del page["/AA"]

            if pdf.Root.get("/Metadata") is not None:
                del pdf.Root["/Metadata"]
                metadata_removed = 1

            docinfo_keys = list(pdf.docinfo.keys())
            if docinfo_keys:
                docinfo_cleared = True
                for key in docinfo_keys:
                    del pdf.docinfo[key]

            if pdf.Root.get("/AcroForm") is not None:
                del pdf.Root["/AcroForm"]
                acroform_removed = 1
            if pdf.Root.get("/Outlines") is not None:
                del pdf.Root["/Outlines"]
                outlines_removed = 1
            if pdf.Root.get("/Names") is not None:
                del pdf.Root["/Names"]
                names_removed = 1

            for key in ("/OpenAction", "/AA", "/AF"):
                if pdf.Root.get(key) is not None:
                    del pdf.Root[key]

            pdf.save(tmp_path)

        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "attempted": True,
        "annotations_removed": annotations_removed,
        "metadata_removed": metadata_removed,
        "docinfo_cleared": docinfo_cleared,
        "acroform_removed": acroform_removed,
        "outlines_removed": outlines_removed,
        "names_removed": names_removed,
        "saved": True,
    }
