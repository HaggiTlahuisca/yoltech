# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""SpanishPack — GLiNER ONNX (4-bit) + Spanish dictionaries + name parser."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Iterable
from pathlib import Path
from threading import Lock

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from yoltech.core.language.base import LanguagePack, NERModel, NERSpan, NoOpNER
from yoltech.core.language.name_parsers.spanish import SpanishNameParser
from yoltech.core.language.packs.spanish._filters import (
    is_spanish_ner_noise,
    iter_spanish_structured_addresses,
)
from yoltech.core.language.packs.spanish.date_forms import SPANISH_DATE_EXTENSION
from yoltech.core.language.packs.spanish.detectors import (
    CompanyEsDetector,
    PersonEsDetector,
)

_LOGGER = logging.getLogger(__name__)

_PACK_DIR = Path(__file__).parent
_MODEL_DIR = _PACK_DIR / "models"
_MODEL_FILENAME = "model_w4_e4.onnx"
_TOKENIZER_FILENAME = "tokenizer.json"
_CONFIG_FILENAME = "gliner_config.json"

# Traducción entre las etiquetas internas que piden los detectores de Yoltech y
# las etiquetas descriptivas que espera GLiNER.
_TO_GLINER_LABEL: dict[str, str] = {
    "PER": "person",
    "ORG": "organization",
    "MISC": "organization",
}
_FROM_GLINER_LABEL: dict[str, str] = {
    "person": "PER",
    "organization": "ORG",
}

_WORD_RE = re.compile(r"\w+(?:[-_]\w+)*|\S")


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -50.0, 50.0)))


def _resolve_threshold(default: float = 0.35) -> float:
    raw = os.environ.get("YOLTECH_GLINER_THRESHOLD")
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        _LOGGER.warning(
            "Valor inválido en YOLTECH_GLINER_THRESHOLD=%r; se usa %.2f.",
            raw,
            default,
        )
        return default
    if not 0.0 < value < 1.0:
        _LOGGER.warning(
            "YOLTECH_GLINER_THRESHOLD=%r fuera de (0, 1); se usa %.2f.",
            raw,
            default,
        )
        return default
    return value


def _select_non_overlapping(
    candidates: list[tuple[float, int, int, str]],
) -> list[tuple[float, int, int, str]]:
    """Selección voraz flat_ner: mayor score primero y, en empate, mayor longitud."""
    ordered = sorted(
        candidates,
        key=lambda item: (item[0], item[2] - item[1]),
        reverse=True,
    )
    selected: list[tuple[float, int, int, str]] = []
    for cand in ordered:
        _, start, end, _ = cand
        overlaps = any(
            start < sel_end and end > sel_start
            for _, sel_start, sel_end, _ in selected
        )
        if not overlaps:
            selected.append(cand)
    selected.sort(key=lambda item: item[1])
    return selected


class _GlinerOnnxNER:
    """Adaptador GLiNER en ONNX puro (onnxruntime + tokenizers, sin PyTorch)."""

    def __init__(
        self,
        model_dir: Path,
        *,
        threshold: float | None = None,
        chunk_words: int = 280,
        chunk_overlap: int = 40,
    ) -> None:
        self._model_dir = model_dir
        self._threshold = _resolve_threshold() if threshold is None else threshold
        self._chunk_words = chunk_words
        self._chunk_overlap = chunk_overlap

        config_path = model_dir / _CONFIG_FILENAME
        if config_path.is_file():
            with config_path.open("r", encoding="utf-8") as fh:
                cfg = json.load(fh)
        else:
            cfg = {}
        self._max_width: int = int(cfg.get("max_width", 12))
        cfg_max_len = int(cfg.get("max_len", 384))
        if self._chunk_words > cfg_max_len:
            self._chunk_words = max(1, cfg_max_len - 16)

        self._tokenizer = Tokenizer.from_file(str(model_dir / _TOKENIZER_FILENAME))
        self._tokenizer.no_truncation()

        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(
            str(model_dir / _MODEL_FILENAME),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {inp.name for inp in self._session.get_inputs()}

    def _split_words(self, text: str) -> list[tuple[str, int, int]]:
        return [(m.group(0), m.start(), m.end()) for m in _WORD_RE.finditer(text)]

    def _detect_chunk(
        self,
        words: list[tuple[str, int, int]],
        gliner_labels: list[str],
        out_label_map: dict[str, str],
        text: str,
    ) -> list[NERSpan]:
        if not words or not gliner_labels:
            return []

        prompt_tokens: list[str] = []
        for label in gliner_labels:
            prompt_tokens.append("<<ENT>>")
            prompt_tokens.append(label)
        prompt_tokens.append("<<SEP>>")

        word_texts = [w[0] for w in words]
        all_tokens = prompt_tokens + word_texts
        encoding = self._tokenizer.encode(all_tokens, is_pretokenized=True)

        input_ids = encoding.ids
        word_ids = encoding.word_ids

        prompt_len = len(prompt_tokens)
        words_mask: list[int] = []
        seen_word_indices: set[int] = set()
        for w_idx in word_ids:
            if w_idx is None or w_idx < prompt_len:
                words_mask.append(0)
            elif w_idx not in seen_word_indices:
                seen_word_indices.add(w_idx)
                words_mask.append(w_idx - prompt_len + 1)
            else:
                words_mask.append(0)

        num_words = len(words)
        span_idx_list: list[list[int]] = []
        span_mask_list: list[bool] = []
        for i in range(num_words):
            for width in range(self._max_width):
                j = i + width
                if j < num_words:
                    span_idx_list.append([i, j])
                    span_mask_list.append(True)
                else:
                    span_idx_list.append([0, 0])
                    span_mask_list.append(False)

        if not span_idx_list:
            return []

        seq_len = len(input_ids)
        feeds: dict[str, np.ndarray] = {
            "input_ids": np.asarray([input_ids], dtype=np.int64),
            "attention_mask": np.ones((1, seq_len), dtype=np.int64),
            "words_mask": np.asarray([words_mask], dtype=np.int64),
            "text_lengths": np.asarray([[num_words]], dtype=np.int64),
            "span_idx": np.asarray([span_idx_list], dtype=np.int64),
            "span_mask": np.asarray([span_mask_list], dtype=bool),
        }
        feeds = {k: v for k, v in feeds.items() if k in self._input_names}

        logits = self._session.run(None, feeds)[0]
        probs = _sigmoid(logits)[0]

        candidates: list[tuple[float, int, int, str]] = []
        num_labels = len(gliner_labels)
        if probs.ndim == 3:
            # Forma estándar GLiNER ONNX: [num_words, max_width, num_classes].
            out_words, out_widths, out_classes = probs.shape
            eff_labels = min(num_labels, out_classes)
            for start_w in range(min(num_words, out_words)):
                max_valid_w = min(out_widths, num_words - start_w)
                for width in range(max_valid_w):
                    scores = probs[start_w, width, :eff_labels]
                    best_label_idx = int(np.argmax(scores))
                    score = float(scores[best_label_idx])
                    if score < self._threshold:
                        continue
                    end_w = start_w + width
                    g_label = gliner_labels[best_label_idx]
                    y_label = out_label_map.get(
                        g_label,
                        _FROM_GLINER_LABEL.get(g_label, g_label.upper()),
                    )
                    candidates.append((score, start_w, end_w + 1, y_label))
        else:
            # Respaldo si alguna exportación entrega [num_spans, num_classes].
            for s_idx, is_valid in enumerate(span_mask_list):
                if not is_valid or s_idx >= probs.shape[0]:
                    continue
                start_w, end_w = span_idx_list[s_idx]
                if start_w >= num_words or end_w >= num_words:
                    continue
                scores = probs[s_idx, :num_labels]
                best_label_idx = int(np.argmax(scores))
                score = float(scores[best_label_idx])
                if score < self._threshold:
                    continue
                g_label = gliner_labels[best_label_idx]
                y_label = out_label_map.get(
                    g_label,
                    _FROM_GLINER_LABEL.get(g_label, g_label.upper()),
                )
                candidates.append((score, start_w, end_w + 1, y_label))

        found: list[NERSpan] = []
        for _, start_w, end_w_excl, y_label in _select_non_overlapping(candidates):
            char_start = words[start_w][1]
            char_end = words[end_w_excl - 1][2]
            found.append(
                NERSpan(
                    label=y_label,
                    text=text[char_start:char_end],
                    start=char_start,
                    end=char_end,
                )
            )
        return found

    def detect(self, text: str, *, entity_labels: Iterable[str]) -> list[NERSpan]:
        wanted_ordered: list[str] = []
        wanted_set: set[str] = set()
        for label in entity_labels:
            upper = label.upper()
            if upper not in wanted_set:
                wanted_set.add(upper)
                wanted_ordered.append(upper)

        gliner_labels: list[str] = []
        out_label_map: dict[str, str] = {}
        for label in wanted_ordered:
            mapped = _TO_GLINER_LABEL.get(label)
            if mapped and mapped not in gliner_labels:
                gliner_labels.append(mapped)
                out_label_map[mapped] = label
        if not gliner_labels:
            return []

        words = self._split_words(text)
        if not words:
            return []

        if len(words) <= self._chunk_words:
            spans = self._detect_chunk(words, gliner_labels, out_label_map, text)
        else:
            spans = []
            step = max(1, self._chunk_words - self._chunk_overlap)
            for idx in range(0, len(words), step):
                chunk = words[idx : idx + self._chunk_words]
                spans.extend(
                    self._detect_chunk(chunk, gliner_labels, out_label_map, text)
                )
                if idx + self._chunk_words >= len(words):
                    break

        seen: set[tuple[str, int, int]] = set()
        unique: list[NERSpan] = []
        for span in spans:
            if span.label not in wanted_set:
                continue
            key = (span.label, span.start, span.end)
            if key not in seen:
                seen.add(key)
                unique.append(span)
        return unique


_ner_singleton: _GlinerOnnxNER | None = None
_ner_lock = Lock()


def _model_files_present() -> bool:
    return (
        (_MODEL_DIR / _MODEL_FILENAME).is_file()
        and (_MODEL_DIR / _TOKENIZER_FILENAME).is_file()
    )


def _load_ner() -> NERModel:
    if not _model_files_present():
        _LOGGER.warning(
            "No se encontraron %s y %s en %s; se usará NoOpNER sin detección neuronal.",
            _MODEL_FILENAME,
            _TOKENIZER_FILENAME,
            _MODEL_DIR,
        )
        return NoOpNER()
    global _ner_singleton
    if _ner_singleton is None:
        with _ner_lock:
            if _ner_singleton is None:
                _ner_singleton = _GlinerOnnxNER(_MODEL_DIR)
    return _ner_singleton


SpanishPack = LanguagePack(
    code="es",
    name="Spanish",
    ner_model_loader=_load_ner,
    availability_check=_model_files_present,
    name_parser=SpanishNameParser(),
    transliteration=None,
    cities_dict=_PACK_DIR / "cities.json",
    regions_dict=_PACK_DIR / "regions.json",
    legal_forms_dict=_PACK_DIR / "legal_forms.json",
    address_markers=(
        "calle",
        "c/",
        "avenida",
        "av.",
        "avda.",
        "plaza",
        "pza.",
        "paseo",
        "carrer",
        "ronda",
        "camino",
        "carretera",
        "ctra.",
        "apartado",
        "piso",
    ),
    ui_translations=None,
    date_extension=SPANISH_DATE_EXTENSION,
    ner_detectors=(PersonEsDetector(), CompanyEsDetector()),
    ner_precedence={
        # Un tramo anclado en una forma jurídica explícita es la señal de empresa más fuerte
        # que ofrecen los documentos en español, así que supera las suposiciones del NER: el
        # propio tramo y, con igual precedencia, cualquier fragmento más corto que la regex de
        # otro paquete extrae del texto legal estándar en español (kf-0016: "DE CAPITAL").
        # Mismo nivel que company_en_legal_form / company_ru_legal_form.
        "company_es_legal_form": 50,
        "person_es": 40,
        "company_es": 30,
    },
    address_ner_filter=is_spanish_ner_noise,
    structured_address_finder=iter_spanish_structured_addresses,
    # Excluye deliberadamente "ciudad" / "estado" / "país": sus valores son ciudades
    # y países, que el modelo ya devuelve, y un país debe seguir sujeto a la opción
    # mask_countries en lugar de forzarse aquí.
    address_value_labels=(
        # Frases completas, con coincidencia exacta: un encabezado que solo empieza con una
        # palabra de domicilio ("Dirección General", "Dirección de correo") no debe habilitar
        # la celda siguiente, así que todo calificador que SÍ forma parte de una etiqueta se escribe completo.
        "domicilio fiscal",
        "domicilio particular",
        "domicilio completo",
        "dirección fiscal",
        "direccion fiscal",
        "colonia",
        "alcaldía",
        "alcaldia",
        "delegación",
        "delegacion",
        "distrito",
        "barrio",
        "municipio",
        "domicilio",
        "dirección",
        "direccion",
    ),
)