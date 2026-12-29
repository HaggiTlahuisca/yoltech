# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Encuentre cada aparición de un texto seleccionado manualmente (§20, Q "enmascarar todas las apariciones").

`ManualOverride` está anclado exactamente a una ubicación, deliberadamente: especificación técnica §1669
rechaza la coincidencia de sólo texto porque una subcadena genérica sobrecoincidiría o
aterrizar en el lugar equivocado. Ese rechazo tiene que ver con la coincidencia *implícita*: la herramienta
decidir por sí solo. Este módulo sirve para el caso contrario: el usuario lo solicita,
ve cuántos lugares se verán afectados y confirma.

La MISMA función cuenta y se aplica. Un recuento calculado mediante una regla y una
aplicación realizada por otro pondría un número delante del usuario que no
No describir lo que sucede, que es el único resultado que esta característica no puede tener.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from typing import TYPE_CHECKING, NamedTuple

from yoltech.core.manual_mask.overrides import ManualOverride, override_span

if TYPE_CHECKING:
    from yoltech.core.models import Entity, ParsedDocument, TextBlock


class Occurrence(NamedTuple):
    """Un lugar donde aparece el texto seleccionado, en coordenadas de bloque."""

    block_id: str
    start: int
    end: int
    text: str


# Tipos de tokens cuya clave canónica colapsa el caso, por lo que cada variante de caso es una masa
# la acción aterriza en UNA ficha. Medido en TokenManager: colapso de EMPRESA/PERSONA/DIRECCIÓN;
# NÚMERO y CANTIDAD no (`abc123` y `ABC123` se convirtieron en `[NÚMERO_1]` y `[NÚMERO_2]`),
# y DATOS colapsa ASCII pero no una I mayúscula con puntos. Para cualquier otro tipo, la coincidencia es
# SENSIBLE a mayúsculas y minúsculas, por lo que una acción no puede dividirse en tokens que deshagan la mitad de cada uno.
_CASE_FOLDING_TOKEN_TYPES = frozenset({"Company", "Person", "Address", "Date"})


def _occurrence_pattern(selected: str, *, case_insensitive: bool = True) -> re.Pattern[str]:
    """Comparador de palabras completas que no distingue entre mayúsculas y minúsculas para una selección.

    Los espacios en blanco coinciden EXACTAMENTE. Ampliarlo a "\\s+" pareció útil: un nombre que
    La fuente cruzó una línea y luego contó una vez, pero rompió la línea.
    promesa de una acción, un token: "Consejo Nórdico" y "Consejo Nórdico" son
    diferentes superficies, y la clave canónica para DATOS (el tipo detrás de "Personalizado",
    que es lo que obtiene una marca no reconocida) no colapsa los espacios en blanco, por lo que
    se convirtió en `[DATA_1]` y `[DATA_2]`. Al hacer clic en cualquiera de los tokens, se reveló solo una parte de
    la máscara a granel. Mesurado.
    """
    flags = re.IGNORECASE if case_insensitive else 0
    return re.compile(rf"(?<!\w){re.escape(selected)}(?!\w)", flags)


MAX_OCCURRENCES = 200
"""Above this, the bulk option is withheld rather than shown with a vague count."""


def bulk_is_supported(parsed: ParsedDocument) -> bool:
    """Si se puede enmascarar cada ocurrencia a la vez en este documento.

    Todos los formatos, excepto un PDF, el escritor activo no puede recortar. Habilitar PDF fue correcto
    pero medido contra UN backend: `PdfWriter` interpola una ejecución parcial desde
    desplazamientos de caracteres, por lo que una selección de tres caracteres pinta 16,2 puntos donde la ejecución abarca
    457,9 puntos. En cambio, el escritor pikepdf necesita `Run.char_widths` y devuelve TODO
    ejecutar sin ellos, y las ejecuciones creadas con OCR nunca los llevan, por lo que en ese backend el
    La misma selección redactaría toda la ejecución y tomaría el texto de la cláusula vecina con
    eso.

    Entonces, la pregunta que se hace aquí no es "¿es esto un PDF?" sino "¿puede el escritor activo recortar un
    ejecución parcial para ESTE documento": o el backend interpola sin anchos, o
    cada tirada tiene anchos de la longitud adecuada.
    """
    if parsed.format != "pdf":
        return True

    from yoltech.core.pdf_backends import resolve_pdf_backend

    if resolve_pdf_backend().clips_partial_runs_without_char_widths:
        return True
    return all(
        run.char_widths is not None and len(run.char_widths) == run.text_end - run.text_start
        for block in parsed.text_blocks
        for run in block.runs
        if run.bbox is not None
    )


def _spans_one_line(block: TextBlock, start: int, end: int) -> bool:
    """Si la coincidencia se encuentra en una sola línea visual de un bloque PDF.

    Se mantiene como defensa en profundidad en lugar de la guardia de carga que alguna vez fue.
    Ahora que una anulación manual conlleva desplazamientos de caracteres en lugar de un bbox, el escritor
    clips por ejecución y una selección que abarque dos líneas produce UN RECTÁNGULO POR LÍNEA:
    la forma correcta, no una unión entre ambas. Por lo tanto, abandonar este cheque sería
    seguro; mantenerlo significa que simplemente no se ofrece una ocurrencia entre líneas, que es una
    menos cosas sobre las que razonar en un camino de redacción.

    Los bloques sin geometría de ejecución (TXT, DOCX, XLSX) no se ven afectados: no hay nada que verificar y
    sus anclajes son desplazamientos de caracteres en lugar de rectángulos.
    """
    boxes = [
        run.bbox
        for run in block.runs
        if run.bbox is not None and run.text_start < end and start < run.text_end
    ]
    if len(boxes) < 2:
        return True
    top, bottom = boxes[0][1], boxes[0][3]
    return all(box[1] < bottom and top < box[3] for box in boxes[1:])


def find_occurrences(
    parsed: ParsedDocument,
    selected: str,
    limit: int = MAX_OCCURRENCES,
    *,
    token_type: str | None = None,
) -> list[Occurrence]:
    """Cada lugar *seleccionado* aparece en el documento, en orden de lectura.

    Reglas de coincidencia, elegidas para que sean más predecibles que inteligentes:

    - sólo palabras completas, por lo que seleccionar "Nexora" nunca enmascara parte de
      "NexoraPagos";
    - no distingue entre mayúsculas y minúsculas, por lo que una selección también cubre la ortografía del encabezado: a
      El contrato escribe el nombre de la parte en prosa y en un bloque de firma en mayúsculas.
      y el lector los considera el mismo nombre;
    - se omite una aparición completamente en minúsculas a menos que la SELECCIÓN sea en sí misma
      minúsculas, O la selección es más de una palabra. Seleccionar "Apple" no debe
      enmascarar "una manzana"; seleccionar "adidas" enmascara "adidas", porque así es como
      la marca está escrita; y seleccionar "John Doe" enmascara "john Doe", porque un
      una frase de dos palabras no es prosa ordinaria y el OCR o el formato reducen
      el caso de un nombre.

    Los espacios en blanco coinciden exactamente (ver `_occurrence_pattern`), y en un PDF una coincidencia
    cruzar un salto de línea también se elimina (consulte `_spans_one_line`).

    Como máximo se devuelven ocurrencias *límite*. Materializar cada partido permite lograr un objetivo común.
    selección corta asignar sin límite: medido, seleccionando "a" en un bloque de 400 KB
    produjo 200 000 objetos y el límite de carga aceptado es 100 MB. la persona que llama
    trata un resultado completo como "demasiados para ofrecer".
    """
    selected = selected.strip()
    if not selected:
        return []

    case_insensitive = token_type is None or token_type in _CASE_FOLDING_TOKEN_TYPES
    pattern = _occurrence_pattern(selected, case_insensitive=case_insensitive)
    allow_lowercase = selected.islower() or len(selected.split()) > 1

    found: list[Occurrence] = []
    for block in parsed.text_blocks:
        for match in pattern.finditer(block.text):
            surface = match.group(0)
            if surface.islower() and not allow_lowercase:
                continue
            if not _spans_one_line(block, match.start(), match.end()):
                continue
            if len(found) >= limit:
                return found
            found.append(
                Occurrence(
                    block_id=block.block_id,
                    start=match.start(),
                    end=match.end(),
                    text=surface,
                )
            )
    return found


def selected_text(parsed: ParsedDocument, block_id: str, start: int, end: int) -> str:
    """El texto que cubre una selección se lee del documento en lugar de la solicitud.

    Mantener la superficie fuera del pedido no es decoración: es lo que impide que un
    el nombre de la parte seleccionada viaje a través de una URL o un campo de formulario a cualquier registro
    (Aislamiento AGENTS.md PII, especificación técnica §20). El cliente envía coordenadas; el
    El servidor lee el texto que ya contiene.
    """
    for block in parsed.text_blocks:
        if block.block_id == block_id:
            if start < 0 or end > len(block.text) or end <= start:
                raise ValueError(f"invalid selection [{start},{end}) for block {block_id!r}")
            return block.text[start:end]
    raise ValueError(f"unknown block_id {block_id!r}")


def masked_spans(
    entities: Iterable[Entity] | None,
    overrides: Iterable[ManualOverride] | None = None,
) -> set[tuple[str, int, int]]:
    """Lugares ocultos en el documento tal como está ahora, en coordenadas de bloque.

    Las entidades de la última ejecución son la AUTORIDAD, y cuando estén disponibles las
    las anulaciones se ignoran: una anulación es una solicitud, una entidad es el resultado. dos
    máscaras manuales superpuestas, `[0,4)` y `[3,8)`, se resuelven solo en `[3,8)`: conflicto
    la resolución mantiene uno, por lo que la unión de las solicitudes sin procesar reclamó "[0,8)", mientras que "Joh"
    Todavía era visible y la máscara se saltó el objetivo. Encontrado por una revisión independiente.

    Los intervalos de anulación se utilizan sólo para la ventana antes de la primera ejecución, donde nada más
    Describe lo que el usuario ha pedido.
    """
    if entities is not None:
        return {(entity.span.block_id, entity.span.start, entity.span.end) for entity in entities}
    return {span for span in (override_span(o) for o in overrides or []) if span is not None}


def pending_targets(
    targets: Sequence[Occurrence],
    spans: Collection[tuple[str, int, int]],
) -> tuple[list[Occurrence], int]:
    """Divida los objetivos masivos en los lugares que aún no están ocultos, además de cuántos ya están.

    Dos cosas hicieron que la oferta fuera engañosa. Las máscaras manuales se acumulan: cada aplicación se reconstruye
    la salida del original con la lista completa, por lo que un lugar enmascarado por un anterior
    La acción masiva todavía está enmascarada y al ofrecerla nuevamente se lee como "la casilla de verificación se detuvo
    trabajando". Y un lugar que los DETECTORES ya estaban enmascarados se contó como libre, por lo que la ventana emergente
    se ofreció a enmascarar cuatro apariciones del nombre de una ciudad de las cuales tres estaban ocultas.

    Un objetivo cuenta como oculto sólo cuando TODO su intervalo está cubierto, por la unión de los
    vanos ocultos en su manzana. Un detector enmascara habitualmente un lapso mayor que el de selección.
    (una ciudad dentro de una dirección completa) y eso todavía cuenta. La superposición por sí sola no lo hizo: con
    `John` enmascarado y `John Doe` seleccionado en todas partes, la primera aparición fue clasificada
    como hecho y dejado leyendo "[Persona_1] Doe" - el apellido visible después de un explícito
    máscara-todo. Encontrado mediante una revisión independiente de las sucursales fusionadas.
    """
    by_block: dict[str, list[tuple[int, int]]] = {}
    for block_id, start, end in spans:
        by_block.setdefault(block_id, []).append((start, end))
    covered = {block_id: _merge_intervals(items) for block_id, items in by_block.items()}

    pending = [
        target for target in targets if not _fully_covered(target, covered.get(target.block_id, ()))
    ]
    return pending, len(targets) - len(pending)


def _merge_intervals(items: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    """Unión de intervalos semiabiertos, en orden. Los adyacentes se unen: `[0,4)` y `[4,8)`
    no dejar ningún carácter visible entre ellos."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(items):
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _fully_covered(target: Occurrence, covered: Collection[tuple[int, int]]) -> bool:
    return any(start <= target.start and target.end <= end for start, end in covered)


def bulk_targets(
    parsed: ParsedDocument,
    block_id: str,
    start: int,
    end: int,
    token_type: str | None = None,
) -> list[Occurrence]:
    """En cada lugar se enmascarará una acción masiva: la ONE enumera tanto el recuento como el uso de aplicación.

    La ventana emergente usó `len(find_occurrences(...))` mientras que la ruta agregó el tramo seleccionado
    siempre que el buscador lo haya omitido (una selección que cruza líneas de PDF, o una dentro de un
    palabra más larga). El número mostrado entonces subestima lo que cambió: una investigación de tres sucesos
    mostró dos y creó tres. Una función, utilizada por ambos, no puede estar en desacuerdo con
    mismo.

    La selección en sí siempre se incluye exactamente una vez (el usuario la señaló) y el
    La superficie se recorta primero para que sus coordenadas coincidan con lo que se contó.
    """
    raw = selected_text(parsed, block_id, start, end)
    lead = len(raw) - len(raw.lstrip())
    surface = raw.strip()
    if not surface:
        return []
    selected_span = Occurrence(
        block_id=block_id,
        start=start + lead,
        end=start + lead + len(surface),
        text=surface,
    )

    targets = [selected_span]
    for occurrence in find_occurrences(parsed, surface, token_type=token_type):
        if (occurrence.block_id, occurrence.start) != (selected_span.block_id, selected_span.start):
            targets.append(occurrence)
    return sorted(targets, key=lambda o: (o.block_id, o.start))[:MAX_OCCURRENCES]
