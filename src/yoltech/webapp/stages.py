# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Modelo de etapas para eventos de progreso de la ESS."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Stage:
    id: str
    i18n_key: str


STAGES: list[Stage] = [
    Stage("parse", "stage.parse"),
    Stage("ocr", "stage.ocr"),
    Stage("detect_dict", "stage.detect_dict"),
    Stage("ner", "stage.detect_ner"),
    Stage("resolve", "stage.resolve"),
    Stage("write", "stage.write"),
    Stage("reduce_pdf", "stage.reduce_pdf"),
]


def render_event(
    *,
    active_id: str,
    entity_count: int = 0,
    progress: float | None = None,
    current: int | float | None = None,
    total: int | float | None = None,
    task_description: str = "",
    skipped_ids: Collection[str] = (),
    t=None,
) -> str:
    """Fragmento HTML de etapas de renderizado para intercambio SSE. `t` es invocable por gettext."""
    if t is None:
        try:
            from yoltech.webapp.i18n import t as _t

            t = _t
        except ImportError:
            t = lambda k, **_: k  # noqa: E731 - respaldo: use la clave como etiqueta

    try:
        active_idx = next(i for i, s in enumerate(STAGES) if s.id == active_id)
    except StopIteration:
        active_idx = 0

    skipped = set(skipped_ids)
    rows = []
    stage_subtext = ""

    for idx, stage in enumerate(STAGES):
        if stage.id in skipped:
            cls, ic = "skipped", "-"
        elif idx < active_idx:
            cls, ic = "done", "✓"
        elif idx == active_idx:
            cls, ic = "active", "●"
        else:
            cls, ic = "todo", "·"

        label = t(stage.i18n_key)
        if idx == active_idx:
            if task_description:
                stage_subtext = task_description
            if current is not None and total is not None and total > 0:
                stage_pct = int((current / total) * 100)
                label += f" ({current}/{total} - {stage_pct}%)"

        rows.append(
            f'<div class="stage {cls}"><span class="ic">{ic}</span> {label}</div>'
        )

    stages_html = "\n".join(rows)

    if current is not None and total is not None and total > 0:
        stage_fraction = current / total
        pct = int(((active_idx + stage_fraction) / len(STAGES)) * 100)
        pct_display = f"{pct}%"
    elif progress is not None:
        pct = int(((active_idx + progress) / len(STAGES)) * 100)
        pct_display = f"{pct}%"
    else:
        pct = int(((active_idx + 0.2) / len(STAGES)) * 100)
        pct_display = f"{pct}% (En curso...)" if active_idx < len(STAGES) else "100%"

    subtext_html = (
        f'<div class="task-desc" style="font-size:11px;color:var(--fg-muted,#64748b);margin-top:4px">{stage_subtext}</div>'
        if stage_subtext
        else ""
    )
    msg = t("processing.entities_found").format(count=entity_count)

    return (
        f'<div class="stages">{stages_html}</div>'
        f"{subtext_html}"
        f'<div class="progress"><div class="bar" style="width:{pct}%"></div></div>'
        f'<div style="font-size:9px;color:var(--fg-subtle);margin-top:6px;display:flex;justify-content:space-between">'
        f"<span>{msg}</span><span>{pct_display}</span></div>"
    )


def skipped_stage_ids_for_path(path: Path, *, pdf_reduce_enabled: bool = True) -> set[str]:
    if path.suffix.lower() == ".pdf":
        return set() if pdf_reduce_enabled else {"reduce_pdf"}
    return {"ocr", "reduce_pdf"}
