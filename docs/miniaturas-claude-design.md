# Miniaturas de efectos para el Ampero Editor (firmware custom de la Hotone Ampero One)

## Qué hay que hacer

Diseñar **6 miniaturas de pedal** (vista cenital de un pedal de guitarra)
para los efectos nuevos de un firmware modificado de la pedalera Hotone
Ampero One. El editor de escritorio (Ampero Editor) muestra una miniatura
por efecto en la lista de efectos del bloque FX; las de los efectos nuevos
tienen que verse como si vinieran de fábrica.

Junto con este texto van miniaturas de fábrica como referencia de estilo
(por ejemplo Bend Fuzz, Face Fuzz, Screamood, Squeezer, Custom Gate, Green
Drive). Hay que imitar su estilo, no copiar ninguna.

## Formato de entrega (obligatorio)

- **PNG con fondo transparente** (RGBA), **140 px de ancho** y **entre 245 y
  250 px de alto** (como las de fábrica). Además de las miniaturas en ese
  tamaño, conviene entregar una versión al doble (280 px de ancho) por si
  hay que retocarlas.
- El editor busca la imagen por el **nombre exacto del efecto**: los
  archivos se tienen que llamar exactamente:
  - `Asym Gate.png`
  - `Wave Shaper.png`
  - `Bazz Fuss.png`
  - `Fuzz Factory.png`
  - `Tone Bender.png`
  - `Tone Bender 4x.png`
- Una sola imagen por efecto (la misma se copia a las carpetas FX1 y FX2
  del editor).

## Estilo de las miniaturas de fábrica (lo que hay que imitar)

- Pedal visto desde arriba, de frente, sin perspectiva ni inclinación,
  ocupando todo el lienzo. Gabinete de aluminio tipo "stompbox" con
  esquinas redondeadas, un color de pintura liso o metalizado, con un
  brillo suave y sutil (sombreado leve en los bordes, nada de fotorrealismo
  extremo ni texturas fuertes).
- **Perillas** negras (o cromadas/plateadas en algunos modelos) con una
  línea indicadora blanca, todas apuntando más o menos al mediodía o un
  poco a la izquierda; cada una con su **nombre debajo** en letra chica
  clara y legible.
- **Interruptores** de palanca chicos (toggle metálico) con su nombre
  debajo, como Fat y Air en Screamood.
- Un **LED** chico (rojo, amarillo o verde) encima del pulsador o entre las
  perillas.
- **Pulsador metálico** (footswitch) redondo cerca del borde de abajo; en
  algunos pedales va dentro de una zona oscura (como el triángulo negro de
  Bend Fuzz o la placa gris de Custom Gate).
- El **nombre del efecto** grande en el centro, con una tipografía con
  carácter (cursiva gruesa, tipo cómic, palo seco grueso, etc.), a veces en
  una placa o etiqueta, y a veces un **subtítulo** chico con el tipo de
  efecto ("Overdrive", "Compressor", "Noise Gate").
- Textos chicos "IN" a la derecha y "OUT" a la izquierda en los bordes
  laterales (las tomas de jack), como en las referencias.
- Todo el texto del pedal en **inglés**.
- Los efectos de fábrica que imitan pedales conocidos usan **nombres
  parecidos y diseño propio** (Bend Fuzz, Face Fuzz): evocan el tipo de
  pedal (forma, color, distribución) **sin copiar logotipos, tipografías de
  marca ni la gráfica real** de ningún fabricante. Hacer lo mismo aquí: los
  nombres son los indicados, pero la gráfica tiene que ser original.
- Cada pedal tiene que distinguirse de un vistazo de los demás y de los de
  fábrica: color propio y distribución acorde a su cantidad de controles.
- Tiene que leerse bien en tamaño chico: pocos detalles finos, buen
  contraste entre el texto y la pintura.

## Los efectos

Para cada uno: qué hace, en qué se basa, los controles exactos (con el
nombre tal como va impreso en el pedal) y una sugerencia de diseño. Las
sugerencias de color y forma son orientativas: se pueden cambiar si queda
mejor, siempre que los pedales sigan siendo distintos entre sí.

### 1. Asym Gate

- **Qué hace:** compuerta de ruido (noise gate) **asimétrica**, un efecto
  original que no imita ningún pedal. Cada mitad de la onda (positiva y
  negativa) tiene su propio umbral y todo lo que queda entre los dos
  umbrales se elimina. Más que una compuerta normal, sirve para sonidos
  entrecortados ("sputter"), rectificados y de octava arriba.
- **Controles (3 perillas + 2 interruptores):**
  - Perillas: **Upper** (umbral de la mitad positiva), **Lower** (umbral de
    la mitad negativa), **Pre-LP** (filtro pasa-bajos antes de los
    umbrales).
  - Interruptores: **Octave up** (invierte la mitad negativa: octava
    arriba), **Aggressive** (deja pasar lo que supera el umbral con nivel
    completo, más áspero).
- **Distribución:** como Screamood: 3 perillas en fila arriba y los 2
  interruptores debajo.
- **Sugerencia:** subtítulo "Asymmetric Gate" o "Noise Gate". La asimetría
  puede aparecer en la gráfica (por ejemplo, un detalle partido en dos
  mitades distintas o una onda cortada arriba y abajo a distintas
  alturas). Color sugerido: gris grafito o azul petróleo oscuro, con
  detalles en un color vivo.

### 2. Wave Shaper

- **Qué hace:** distorsión por **modelado de onda** (waveshaper), efecto
  original. Cada muestra de la señal pasa por una curva suave (un polinomio
  de grado 4) definida por cinco puntos: la salida para las entradas −1,
  −0.5, 0, +0.5 y +1. Por defecto la curva es una recta y el sonido no
  cambia; moviendo los puntos se consiguen saturaciones, pliegues y
  distorsiones asimétricas.
- **Controles (7 perillas):** **Tap -1**, **Tap -0.5**, **Tap 0**,
  **Tap +0.5**, **Tap +1** (la salida de cada uno de los cinco puntos de la
  curva), **Gain** (ganancia de entrada) y **Pre-LP** (filtro pasa-bajos
  antes de la curva).
- **Distribución:** como Squeezer (7 perillas): 4 perillas arriba y 3
  debajo; en el editor van en ese orden (Tap -1, Tap -0.5, Tap 0, Tap +0.5
  arriba; Tap +1, Gain, Pre-LP abajo).
- **Sugerencia:** aspecto de "laboratorio" o sintetizador: un dibujo chico
  de una curva de transferencia en forma de S o una onda deformada.
  Subtítulo "Waveshaper". Color sugerido: violeta o morado oscuro
  metalizado.

### 3. Bazz Fuss

- **Qué hace:** fuzz de un solo transistor, modelo del circuito del
  **Bazz Fuss** de Home Brew Electronics (un pedal casero muy conocido:
  un transistor con un diodo del colector a la base). Sonido de fuzz
  áspero y saturado.
- **Controles (2 perillas + 2 interruptores):**
  - Perillas: **Gain** (ganancia de entrada), **Volume** (nivel de salida).
  - Interruptores: **R1** (resistencia de colector: 10k o 100k, cambia el
    carácter del fuzz) y **Transistor** (elige el transistor: MPSA13
    Darlington o 2N3904).
- **Distribución:** 2 perillas arriba y los 2 interruptores debajo (como
  Screamood, pero con dos perillas).
- **Sugerencia:** pedal casero, simple y robusto (estética DIY). Subtítulo
  "Fuzz". Color sugerido: naranja o amarillo mostaza.

### 4. Fuzz Factory

- **Qué hace:** fuzz de germanio de **cinco perillas** con compuerta,
  compresión y **autooscilación** (chirridos y tonos que se disparan
  solos), del tipo del clásico fuzz de cinco perillas de los años 90.
  Modelo híbrido ajustado a una simulación del circuito.
- **Controles (5 perillas):** **Drive** (cantidad de fuzz), **Volume**
  (nivel), **Gate** (corta la cola y los chirridos), **Comp** (fuzz más
  suave y comprimido) y **Stab** (estabilidad: a la derecha el fuzz es
  estable; hacia la izquierda chirría y oscila).
- **Distribución:** 5 perillas: 3 arriba y 2 abajo, o las 5 en una fila
  ancha si entran.
- **Sugerencia:** estética de pedal "boutique" con gráfica dibujada a mano
  (fábrica, engranajes, chispas o una onda que se descontrola), pero
  original. Subtítulo "Germanium Fuzz". Color sugerido: verde petróleo o
  cobre.

### 5. Tone Bender

- **Qué hace:** modelo de circuito del fuzz de germanio de **tres perillas**
  del tipo **Tone Bender MK III** (Sola Sound, años 60): una primera etapa
  Darlington que alimenta un transistor de germanio con fuga, con un
  control de tono que pasa de graves a agudos. Fuzz cálido, grueso y
  vintage.
- **Controles (3 perillas):** **Tone** (de graves a la izquierda a agudos a
  la derecha), **Volume** (nivel de salida; en 0 no suena) y **Fuzz**
  (cantidad de fuzz).
- **Distribución:** 3 perillas en una fila (como Green Drive).
- **Sugerencia:** estética británica de los 60: pintura gris martillada,
  dorada o plateada, perillas tipo "chicken head" o de baquelita y
  tipografía retro. Subtítulo "MK III Fuzz" o "Germanium Fuzz". Sin copiar
  la gráfica del pedal original.

### 6. Tone Bender 4x

- **Qué hace:** la **versión liviana** del Tone Bender: el mismo circuito y
  las mismas perillas, calculado con sobremuestreo 4x y tablas en lugar de
  8x, con un 40 % menos de uso del procesador. Suena prácticamente igual.
  Existe para poder usarlo en cadenas largas de efectos y para
  compararlo con el original.
- **Controles (3 perillas):** **Tone**, **Volume**, **Fuzz** (igual que el
  Tone Bender).
- **Distribución:** igual que el Tone Bender.
- **Sugerencia:** el mismo diseño del Tone Bender (que se note que es la
  misma familia) con una diferencia clara: otro color de pintura (por
  ejemplo, si el Tone Bender es gris martillado, este en negro o azul
  oscuro) y un distintivo "4x" o "Lite" visible junto al nombre.

## Resumen de controles

| Archivo | Perillas | Interruptores |
|---|---|---|
| `Asym Gate.png` | Upper, Lower, Pre-LP | Octave up, Aggressive |
| `Wave Shaper.png` | Tap -1, Tap -0.5, Tap 0, Tap +0.5, Tap +1, Gain, Pre-LP | – |
| `Bazz Fuss.png` | Gain, Volume | R1, Transistor |
| `Fuzz Factory.png` | Drive, Volume, Gate, Comp, Stab | – |
| `Tone Bender.png` | Tone, Volume, Fuzz | – |
| `Tone Bender 4x.png` | Tone, Volume, Fuzz | – |

## Lista de control

- [ ] 6 PNG con fondo transparente, 140 px de ancho y 245–250 px de alto
  (más una versión de 280 px de ancho).
- [ ] Nombres de archivo exactos (con mayúsculas y espacios).
- [ ] Controles con los nombres exactos de la tabla, en inglés.
- [ ] Estilo coherente con las miniaturas de fábrica de referencia: vista
  cenital, perillas, LED, pulsador, nombre grande, IN/OUT a los costados.
- [ ] Gráfica original: sin logotipos ni gráfica real de otras marcas.
- [ ] Cada pedal se distingue de los demás y de los de fábrica.
- [ ] Legible en tamaño chico.
