# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de URL: expresión regular independiente del idioma.

Ver la especificación técnica §6 (``URLDetector`` → ``[DATA]``) y la regla 4 de
"Resolución de conflictos" de §6: ``EmailDetector`` gana a ``URLDetector`` cuando
hay una ``@``. Ese orden ya está codificado: ``email`` tiene precedencia 80 y
``url`` 50, así que este detector no necesita revisar correos por su cuenta.

Por qué una URL es dato personal: un enlace de perfil lleva a la persona en su
ruta (``linkedin.com/in/a-ramirez``, ``github.com/jsmith``), y el sitio de una
empresa identifica a la contraparte igual que su nombre. Dejarlas en un documento
con todos los nombres enmascarados anula el propósito.
"""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

# Etiqueta de un nombre de host: letras y dígitos, con guiones internos permitidos
# y sin guion al inicio ni al final. No se internacionaliza a propósito: un host en
# punycode se sigue detectando por su forma ASCII.
# Las letras Unicode se incluyen a propósito: con una clase solo ASCII, la
# alternativa de esquema detectaba "https://b" dentro de "https://büro.de/kunde",
# y el redactor emitía un token seguido de "üro.de/kunde" todavía visible. Eso es
# una redacción parcial, peor que no detectar nada.
_LABEL = r"[^\W_](?:[\w\-]{0,61}[^\W_])?"

# Vocabulario de sufijos públicos, deliberadamente corto: los sufijos genéricos que
# un documento legal realmente trae, más los códigos de país que este producto ya
# soporta. Un sufijo de dos letras no puede aceptarse en bloque: "S.A. de C.V." y
# "Av. Insurgentes" se convertirían en URL. Por eso un sufijo que no está en la
# lista solo cuenta si la cadena también trae un esquema o "www.".
_KNOWN_SUFFIX = (
    r"com|org|net|edu|gov|int|mil|info|biz|io|co|ai|app|dev|me|tv|cc|"
    r"ru|es|mx|it|de|fr|uk|us|ca|br|ar|cl|pe|nl|pl|pt|se|no|fi|dk|ch|at|be|"
    r"cz|gr|hu|ie|il|in|jp|kr|cn|au|nz|za|tr|ua|by|kz"
)

# Todo lo que sigue al host: ruta, consulta y fragmento. La clase final de caracteres
# excluye la puntuación que una oración pone después de una URL (".", ",", ")",
# ";", ":", "!", "?", comillas), así "ver linkedin.com/in/x." no se come el punto
# final, y una ruta que termina en diagonal se conserva.
# Userinfo opcional. Sin él, "https://user@intranet/private" solo detectaba
# "https://user": la autoridad se cortaba en la "@", EmailDetector no reclama un
# host de intranet, y el resto de la URL quedaba visible.
# Userinfo, sin la puntuación que los documentos usan para juntar campos. La RFC 3986
# sí permite ";" y "," en userinfo, pero un documento escribe
# "Website:https://example.com;Email:foo@example.com" con mucha más frecuencia de
# lo que las escribe en credenciales. Aceptarlas hacía que el tramo de la URL se
# comiera el correo siguiente, que quedaba sin enmascarar como entidad EMAIL propia.
_USERINFO = r"(?:[^\s@/:;,]+(?::[^\s@/;,]*)?@)?"
# Una autoridad IPv6 entre corchetes es una forma estándar de host. Sin ella,
# "https://[2001:db8::1]/users/j-smith" no detectaba nada y la ruta identificadora
# quedaba visible. Dentro de los corchetes solo van dígitos hexadecimales, dos
# puntos y puntos, así que no puede comerse texto normal entre corchetes
# ("ver [nota 1] abajo").
_IPV6_HOST = r"\[[0-9A-Fa-f:.]+\]"
_PORT = r"(?::\d{1,5})?"
# Dos formas: un delimitador seguido de contenido que no termina en puntuación de
# oración, o una diagonal final suelta. Sin la segunda alternativa, "https://example.com/"
# solo detectaba hasta el host y la salida decía "[DATA_1]/", lo que contradice la
# promesa de cubrir la URL completa.
_TAIL = r"(?:[/?#][^\s<>\"'«»]*[^\s<>\"'«».,;:!?)\]}]|/)?"

_URL = re.compile(
    # 1. Cualquier cosa con esquema explícito; el sufijo no importa.
    r"(?:\b[A-Za-z][A-Za-z0-9+.\-]*://"
    + _USERINFO
    + r"(?:"
    + _IPV6_HOST
    + r"|"
    + _LABEL
    + r"(?:\."
    + _LABEL
    + r")*)"
    + _PORT
    + _TAIL
    + r")"
    # 2. Un host "www.": inequívoco aun con un sufijo poco común.
    r"|(?:\bwww\.(?:" + _LABEL + r"\.)*" + _LABEL + _PORT + _TAIL + r")"
    # 3. Un host suelto, solo con un sufijo público conocido, para que la prosa
    #    abreviada normal ("Av. Insurgentes", "S.A. de C.V.", "Fig. 2") no sea URL.
    r"|(?:\b"
    + _LABEL
    + r"(?:\."
    + _LABEL
    + r")*\.(?:"
    + _KNOWN_SUFFIX
    + r")\b"
    + _PORT
    + _TAIL
    + r")",
    re.IGNORECASE | re.UNICODE,
)

_PUBLIC_DOMAIN_RE = re.compile(r"\.(?:gob|edu|org)\.mx(?:$|[/:?#])", re.IGNORECASE)

# Una coincidencia que en realidad es la mitad de dominio de un correo. La resolución
# de conflictos la descartaría de todos modos (correo gana a URL), pero emitirla
# aparecería en los conteos de retroalimentación y en las métricas por detector como
# un acierto DATA fantasma, así que se filtra desde la fuente.
#
# La prueba es simplemente "el carácter anterior es una @". Una versión anterior
# además exigía que el carácter antes de la @ fuera ASCII, lo que no detectaba una
# parte local no ASCII: "юзер@example.com" emitía "example.com" como DATA mientras
# la parte local identificadora quedaba visible. Una redacción parcial, lo peor de
# los dos mundos.


class UrlDetector:
    """Detecta direcciones web y enlaces de perfil en cualquier parte del documento."""

    name: str = "url"
    token_type: TokenType = TokenType.DATA
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        del context  # La forma de la URL no depende del idioma del documento
        entities: list[Entity] = []
        for block in blocks:
            for match in _URL.finditer(block.text):
                if match.start() > 0 and block.text[match.start() - 1] == "@":
                    continue
                if _PUBLIC_DOMAIN_RE.search(match.group(0)):
                    continue
                entities.append(
                    Entity(
                        type=TokenType.DATA,
                        text=match.group(0),
                        span=TextSpan(
                            block_id=block.block_id,
                            start=match.start(),
                            end=match.end(),
                        ),
                        detector=self.name,
                    )
                )
        return entities
