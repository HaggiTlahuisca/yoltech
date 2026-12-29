# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Analizador de nombres completos en español.

Los nombres en español normalmente llevan un nombre de pila (a veces dos) seguido de
*dos* apellidos, paterno y materno, y los apellidos pueden incluir partículas:

- "Juan García López"        — nombre + apellido paterno + apellido materno
- "José Antonio Martín Vega" — dos nombres + paterno + materno
- "María de la Cruz Soto"    — partícula preposicional ("de la") dentro del apellido
- "Ana Ruiz y Pérez"         — conjunción ("y") que une dos apellidos
- "García"                   — apellido solo

Conservador por diseño: esto vive en un redactor, así que cuando la frontera entre
nombre y apellido es ambigua se conservan MÁS tokens en el apellido.
Enmascarar de más es más seguro que filtrar.
"""

from __future__ import annotations

from yoltech.core.language.base import PersonName

# Prepositional particles: the surname group *starts at* the particle.
_PREPOSITIONS = {"de", "del", "la", "las", "los"}
# Conjunctions joining two surnames: the surname group starts *one token before*
# the conjunction (the first surname precedes it).
_CONJUNCTIONS = {"y", "i"}
_PARTICLES = _PREPOSITIONS | _CONJUNCTIONS


class SpanishNameParser:
    def parse(self, text: str) -> PersonName:
        tokens = text.split()
        if not tokens:
            return PersonName(surname="")
        if len(tokens) == 1:
            return PersonName(surname=tokens[0])

        # Una partícula preposicional al inicio significa que toda la cadena es un grupo
        # de apellidos (p. ej. "de la Cruz", "del Toro"): el token 0 forma parte del
        # apellido, no de un nombre de pila. Sin esta guarda, el ciclo de abajo omite el
        # índice 0 y separa la partícula en `given1` (Q-028 #2).
        if tokens[0].lower() in _PREPOSITIONS:
            return PersonName(surname=" ".join(tokens))

        # Localiza el primer token de partícula (omitiendo el índice 0, que siempre es un
        # nombre de pila) para decidir dónde empieza el grupo de apellidos.
        surname_start: int | None = None
        for i, tok in enumerate(tokens):
            if i == 0:
                continue
            low = tok.lower()
            if low in _PREPOSITIONS:
                # La partícula preposicional pertenece al apellido → el apellido empieza aquí.
                surname_start = i
                break
            if low in _CONJUNCTIONS:
                # La conjunción une dos apellidos → el apellido empieza un token
                # antes (el primer apellido está justo antes de la conjunción).
                surname_start = i - 1
                break

        if surname_start is None:
            # Sin partícula: los dos últimos tokens son los apellidos paterno y materno;
            # todo lo anterior son nombres de pila.
            surname_start = len(tokens) - 2

        given = tokens[:surname_start]
        surname_tokens = tokens[surname_start:]

        given1 = given[0] if len(given) >= 1 else None
        given2 = given[1] if len(given) >= 2 else None
        return PersonName(
            surname=" ".join(surname_tokens),
            given1=given1,
            given2=given2,
        )
