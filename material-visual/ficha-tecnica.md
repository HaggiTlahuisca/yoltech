<!-- SPDX-FileCopyrightText: 2026 Haggi Tlahuisca -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

### 📖 Concepto y Narrativa Visual

*   **Concepto Central:** *Yolotl* (corazón, núcleo en náhuatl) + *Tech* (tecnología). El corazón representa el núcleo del documento legal; la tecnología es el medio para protegerlo.
*   **Narrativa Visual:** Xolotl, el perro guía del inframundo mexica, custodia el corazón del documento. La mitad izquierda (roja, sólida) es el texto original, lo humano y lo legal. La mitad derecha (verde, pixelada) es la anonimización: la información se desintegra en datos protegidos. Xolotl no destruye el corazón, lo guía hacia su nueva forma segura.
*   **Simbología:**
    *   **Xolotl:** Guía, protección, tránsito seguro entre dos estados.
    *   **Corazón:** El documento legal, el núcleo que se debe resguardar.
    *   **Píxeles verdes:** La anonimización como proceso digital irreversible.
    *   **Círculo de grecas aztecas:** El marco cultural, el códice, el sello de autenticidad.
*   **Estética General:** "Laboratorio legal prehispánico". Mezcla de grabado en piedra (grecas, Xolotl con joyería) y píxel-art (desintegración digital). Contraste entre lo ancestral y lo digital, lo sólido y lo etéreo.

---

### 🎨 Paleta de Colores (Definitiva)

Esta paleta se deriva directamente del isologo y se alinea con la identidad de laboratorio legal:

| Rol | Nombre | HEX | Uso |
| :--- | :--- | :--- | :--- |
| **Fondo Principal** | Pizarra Profunda | `#1A1A1A` | Fondo base del sitio (casi negro, más profundo que el gris anterior) |
| **Fondo Secundario** | Carbón Ahumado | `#2C2C2C` | Tarjetas, paneles, modales |
| **Fondo Documento** | Papel Amate | `#F0EAE0` | Área de lectura del documento (beige cálido, no blanco puro) |
| **Acento Primario** | Rojo Cochinilla | `#960018` | Corazón, redacciones, alertas, botón "Anonimizar" |
| **Acento Secundario** | Verde Jade | `#00A86B` | Píxeles, éxito, confirmaciones, botón "Proteger" |
| **Acento Terciario** | Oro Antiguo | `#C9A227` | Detalles de Xolotl, grecas, líneas divisorias, iconografía |
| **Texto Principal** | Crema Pergamino | `#EDE6D6` | Títulos y texto sobre fondo oscuro (más cálido que el blanco puro) |
| **Texto Secundario** | Ceniza | `#A8A8A8` | Texto descriptivo, subtítulos |
| **Texto Documento** | Tinta de Carbón | `#1E1E1E` | Texto sobre el área de documento clara |

---

### ✍️ Tipografía

*   **Títulos y Marca (Logo):** **Cinzel** o **Playfair Display** — serif clásica con una "Y" estilizada que imita grabado en piedra. Transmite peso legal y ancestral. *(La del isologo parece una serif decorativa con swash en la Y; Playfair Display Black es la más cercana disponible en Google Fonts).*
*   **Cuerpo y UI:** **Source Sans 3** (o **Inter**) — sans-serif limpia, técnica, legible a tamaños pequeños.
*   **Documentos Legales:** **Lora** — serif para el área de lectura del documento, legibilidad en bloques largos de texto.
*   **Eslogan:** **Cinzel** en versalitas (small caps) con tracking amplio, como en el isologo.

---

### 🖼️ Ficha del Logo (Isologo)

*   **Composición:** Emblema circular centrado, Xolotl en la cúspide custodiando el corazón partido. Tipografía debajo con separador de línea + rombo jade. Eslogan en versalitas bajo el nombre.
*   **Usos:** Header del sitio, splash screen, documentación, README, presentaciones.
*   **No usar en:** Tamaños menores a 120px de ancho (ahí se usa el ícono).

---

### 🔲 Ficha del Ícono

*   **Composición:** Xolotl + corazón partido (rojo sólido / verde pixelado), sin texto, fondo oscuro.
*   **Usos:** Favicon, PWA, barra de herramientas, estados de la app.
*   **Restricciones:** Requiere margen de respeto del 20% del tamaño total. No rotar. No cambiar la dirección de la desintegración.

---

### 📐 Reglas de Uso

*   **Área de respeto:** Mínimo el ancho de la letra "Y" alrededor del isologo.
*   **Tamaño mínimo:** Isologo 120px de ancho; ícono 16px.
*   **Fondos permitidos:** Pizarra Profunda (`#1A1A1A`), Carbón Ahumado (`#2C2C2C`), Papel Amate (`#F0EAE0`).
*   **Versiones monocromas:** Crear una en crema sobre negro y otra en tinta sobre papel, para sellos y fax legal.

---

### 💻 Variables CSS para tu tema

```css
:root {
  /* Fondos */
  --bg-primary: #1A1A1A;
  --bg-secondary: #2C2C2C;
  --bg-document: #F0EAE0;

  /* Acentos */
  --accent-primary: #960018;
  --accent-secondary: #00A86B;
  --accent-tertiary: #C9A227;

  /* Texto */
  --text-primary: #EDE6D6;
  --text-secondary: #A8A8A8;
  --text-document: #1E1E1E;

  /* Tipografía */
  --font-brand: 'Playfair Display', serif;
  --font-body: 'Source Sans 3', sans-serif;
  --font-document: 'Lora', serif;
}
```