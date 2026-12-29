# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Spanish person detector — NER PER + ES pack.

Thin wrapper over the shared NER base: it runs the es model, then applies the
Spanish noise filter (:mod:`._es_filters`) to drop the form-field labels,
ALL-CAPS headers, acronyms, reference codes and sentence fragments the es
model otherwise mislabels as PERSON. A surviving span must additionally LOOK
like a name (>= 2 capitalized alpha tokens, no digits); trailing separator
junk ("Nombre | Período") is trimmed so a real name is not lost with its noise.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from yoltech.core.detection.ner_base import (
    _document_language_blocks_detector,
    _NerDetectorBase,
)
from yoltech.core.language.base import NERSpan
from yoltech.core.language.packs.spanish._filters import (
    extend_all_caps_company_left,
    has_legal_form_suffix,
    is_country_name,
    is_mexican_location,
    is_public_entity,
    is_pure_legal_form,
    is_short_acronym,
    is_single_word_company,
    is_spanish_ner_noise,
    iter_quoted_company_spans,
    iter_spanish_company_fallbacks,
    legal_form_right_after,
    looks_like_person_name,
    trim_trailing_junk,
)
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType, YoltechConfig

_PERSON_HONORIFIC_RE = re.compile(
    r"\b(?:C\.|Ciudadan[oa]|Lic\.|Licenciado[a]?|Ing\.|Ingeniero[a]?|Dr\.|Dra\.|Doctor[a]?|Mtr[oa]\.|Maestr[oa]|C\.?P\.?)\s+"
    r"([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑa-záéíóúñ\s]{2,50})\b"
)


class PersonEsDetector(_NerDetectorBase):
    name: str = "person_es"
    token_type: TokenType = TokenType.PERSON
    enabled_by_default: bool = True
    requires_language: list[str] | None = ["es"]  # noqa: RUF012
    _ner_labels: ClassVar[tuple[str, ...]] = ("PER",)
    _lang_code: ClassVar[str] = "es"

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        entities: list[Entity] = []
        for entity in super().detect(blocks, context):
            text = entity.text
            # Trim trailing separator junk first so a real name embedded in a
            # tabular span ("Alejandro Ramírez Torres | Período") survives.
            trimmed = trim_trailing_junk(text)
            if trimmed and trimmed != text:
                shift = entity.text.find(trimmed)
                if shift >= 0:
                    entity = entity.model_copy(
                        update={
                            "text": trimmed,
                            "span": TextSpan(
                                block_id=entity.span.block_id,
                                start=entity.span.start + shift,
                                end=entity.span.start + shift + len(trimmed),
                            ),
                        }
                    )
                    text = trimmed
            if (
                is_spanish_ner_noise(text)
                or is_short_acronym(text)
                or not looks_like_person_name(text)
            ):
                continue
            entities.append(entity)

        # Structural pass for honorific-prefixed names (C. SAMUEL BARAJAS, Lic. JOSÉ GARCÍA)
        for block in blocks:
            for match in _PERSON_HONORIFIC_RE.finditer(block.text):
                name_text = match.group(1).strip()
                if looks_like_person_name(name_text):
                    entities.append(
                        Entity(
                            type=self.token_type,
                            text=name_text,
                            span=TextSpan(
                                block_id=block.block_id,
                                start=match.start(1),
                                end=match.end(1),
                            ),
                            detector=self.name,
                            language=self._lang_code,
                        )
                    )
        return _drop_contained(entities)


#: Detector name for spans anchored on an explicit legal form (see
#: SpanishPack.ner_precedence, which ranks it above plain NER company spans).
_COMPANY_ES_LEGAL_FORM = "company_es_legal_form"


class CompanyEsDetector(_NerDetectorBase):
    name: str = "company_es"
    token_type: TokenType = TokenType.COMPANY
    enabled_by_default: bool = True
    requires_language: list[str] | None = ["es"]  # noqa: RUF012
    _ner_labels: ClassVar[tuple[str, ...]] = ("ORG", "MISC")
    _lang_code: ClassVar[str] = "es"

    def _accept_span(self, span: NERSpan, block_text: str) -> bool:
        if span.label == "MISC":
            return (
                has_legal_form_suffix(span.text)
                or legal_form_right_after(block_text, span.end) is not None
            )
        return True

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        # The structural passes below read raw block text, so the base class's
        # language gate around the NER pass is not enough — without this check
        # Spanish legal-form patterns would fire on English documents and their
        # long spans would outrank the correct English company entities.
        if _document_language_blocks_detector(context.get("language_hint"), self.requires_language):
            return []
        cfg = context.get("config")
        mask_pub = isinstance(cfg, YoltechConfig) and cfg.mask_public_entities
        block_texts = {block.block_id: block.text for block in blocks}
        entities: list[Entity] = []
        for entity in super().detect(blocks, context):
            text = entity.text
            if is_spanish_ner_noise(text):
                continue
            if is_country_name(text) or is_mexican_location(text):
                continue
            if not mask_pub and is_public_entity(text):
                continue
            # Filter spans preceded by person honorifics (C. / Lic. / Ing.)
            btext = block_texts.get(entity.span.block_id, "")
            pre = btext[max(0, entity.span.start - 12) : entity.span.start]
            if re.search(r"\b(?:C\.|Lic\.|Ing\.|Dr\.|Dra\.|C\.?P\.?)\s*$", pre, re.IGNORECASE):
                continue
            if is_pure_legal_form(text):
                continue
            # Single-word company: keep only if it carries a legal-form suffix.
            # A bare single capitalized token (BBVA, GreenLeaf) is kept too —
            # only labels/brands are removed, and those were already dropped by
            # is_spanish_ner_noise above.
            if is_single_word_company(text) and not has_legal_form_suffix(text):
                if not text.strip()[:1].isupper():
                    continue
            entities.append(_promote_legal_form_span(_absorb_trailing_suffix(entity, block_texts)))
        entities.extend(self._structural_company_entities(blocks, entities))
        return _drop_contained(entities)

    def _structural_company_entities(
        self,
        blocks: list[TextBlock],
        existing: list[Entity],
    ) -> list[Entity]:
        """Spans located by structure rather than by NER.

        Two shapes, both anchored on an explicit legal form: a quoted
        denomination (`"DENOMINACIÓN", LEGAL FORM`) and a bare capitalized name
        run (`Name, LEGAL FORM`). The es model handles both unreliably — it may
        return the name as a MISC span, split it in two, or miss it entirely —
        and on a construction this explicit a redactor must not depend on the
        model. Fragments already collected end up inside the new span and are
        removed by :func:`_drop_contained`.
        """
        found: list[Entity] = []
        for block in blocks:
            matches = list(iter_quoted_company_spans(block.text))
            matches.extend(
                match
                for match in iter_spanish_company_fallbacks(block.text)
                # A quoted span already covers its legal form; the bare-name
                # fallback would otherwise re-report the tail of it.
                if not any(q.start <= match.start and match.end <= q.end for q in matches)
            )
            for match in matches:
                same_span = [
                    entity
                    for entity in existing
                    if entity.span.block_id == block.block_id
                    and entity.span.start == match.start
                    and entity.span.end == match.end
                ]
                if same_span:
                    # NER (after suffix absorption) already covers exactly this
                    # span, so re-reporting it would only create a duplicate.
                    # Its precedence is already settled: every structural match
                    # ends in a legal form, so _promote_legal_form_span has
                    # promoted the NER entity to _COMPANY_ES_LEGAL_FORM.
                    continue
                found.append(
                    Entity(
                        type=self.token_type,
                        text=match.text,
                        span=TextSpan(
                            block_id=block.block_id,
                            start=match.start,
                            end=match.end,
                        ),
                        # Reported under its own name so the pack can rank a
                        # legal-form-anchored span above bare NER guesses, the
                        # same way company_en_legal_form outranks company_en.
                        detector=_COMPANY_ES_LEGAL_FORM,
                        language=self._lang_code,
                    )
                )
        return found


def _promote_legal_form_span(entity: Entity) -> Entity:
    """Report a span that ends in a legal form under ``company_es_legal_form``.

    The legal form is the evidence, not whoever found the span: a name carrying
    one is anchored on it whether the structural pass reproduced the span or NER
    got there first. Left at ``company_es`` (precedence 30) such a span is
    evicted by any 45/50 hit from another pack, and the part of the name outside
    that hit goes unmasked.

    The condition used to be much narrower — a structural match had to equal the
    NER span EXACTLY — which failed whenever a legal form sits MID-name. In
    "USA CORP MÉXICO, S.A. de C.V." the Anglo "CORP" ends the leftward walk, so
    the structural pass yields "USA CORP" and "MÉXICO, S.A. de C.V." and neither
    equals the correct NER span over the whole string; company_en_legal_form then
    claimed "USA CORP" at precedence 50 and evicted it, leaking
    "MÉXICO, S.A. de C.V.". Testing the span's own text instead has no such gap.
    """
    if entity.detector == _COMPANY_ES_LEGAL_FORM or not has_legal_form_suffix(entity.text):
        return entity
    return entity.model_copy(update={"detector": _COMPANY_ES_LEGAL_FORM})


def _absorb_trailing_suffix(entity: Entity, block_texts: dict[str, str]) -> Entity:
    """Extend a company span over a legal-form suffix that directly follows it
    in the block text ("GreenLeaf Organics Corp." + ", S.A. de C.V."), then over
    the ALL-CAPS words the model dropped from the left ("TIENDAS" + "GLOBALES,
    S.A.B. de C.V.")."""
    block_text = block_texts.get(entity.span.block_id, "")
    new_end = legal_form_right_after(block_text, entity.span.end)
    end = entity.span.end if new_end is None else new_end
    start = entity.span.start
    # The left extension is gated on the span actually carrying a legal form —
    # that is what proves it is a company and makes absorbing neighbouring words
    # safe.
    if has_legal_form_suffix(block_text[start:end]):
        start = extend_all_caps_company_left(block_text, start)
    if (start, end) == (entity.span.start, entity.span.end):
        return entity
    return entity.model_copy(
        update={
            "text": block_text[start:end],
            "span": TextSpan(
                block_id=entity.span.block_id,
                start=start,
                end=end,
            ),
        }
    )


def _drop_contained(entities: list[Entity]) -> list[Entity]:
    """Drop spans fully contained in another span of the same block — the
    model's separate ORG span over the suffix ends up inside the extension."""
    kept: list[Entity] = []
    for entity in entities:
        contained = any(
            other is not entity
            and other.span.block_id == entity.span.block_id
            and other.span.start <= entity.span.start
            and entity.span.end <= other.span.end
            and (other.span.start, other.span.end) != (entity.span.start, entity.span.end)
            for other in entities
        )
        if not contained:
            kept.append(entity)
    return kept
