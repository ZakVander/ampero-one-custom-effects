# Tone Bender MK III: referencia de ngspice

Esquemático del Sola Sound "ToneBender 3-Knob" según Fuzz Central y el
análisis del MkIII de Coda Effects (coinciden en todos los valores). El
netlist es trabajo propio a partir de ellos.

| Archivo | Contenido |
|---|---|
| `tone_bender.cir` | El circuito, con las perillas como parámetros 0..1 (`rf`, `tn`, `vr`); no incluye fuente ni análisis |
| `modelos.lib` | OC44 (Holmes, Holters y van Walstijn, DAFx-17; tarjeta de G. Whitehead, MIT), OC44L (Q3, con más fuga) y 1N270 |
| `ref/caracterizacion.json` | Punto de operación, pequeña señal, senos, notas y ráfaga (`tools/tb_ref.py`) |
| `ref/ondas.npz` | Formas de onda a 44.1 kHz; **no se versiona** (11 MB): `tools/tb_ref.py` la regenera en ~20 s |

Correr en el contenedor `dsp_ubuntu`: `python3 -B tools/tb_ref.py`.

## Decisiones

- **Transistores:** el MK III usaba germanios sin marcar (OC75 y
  similares). Se usa el OC44 de Holmes et al., el germanio PNP de baja
  señal con parámetros medidos mejor documentado.
- **Q3 con fuga:** Q3 no tiene resistencia de base; se polariza solo con
  las fugas (por eso el circuito pide un germanio "con fuga"). Con el OC44
  tal cual queda casi cortado (colector a −4.17 V). OC44L sube ISC de
  213.5n a 1.12u para llevar el colector a −2.0 V (notas de armado: ~−2 V,
  base cerca de tierra). Muy sensible: 1.0u da −2.29 V y 2u satura Q3.
- **1N270:** no hay tarjeta publicada; valores típicos de germanio de
  señal (IS = 200n, N = 1.3, RS = 5, BV = 100).
- **Fuente ideal** a la entrada (en la Ampero la guitarra ya pasó por el
  buffer y el conversor) y carga de 1 MΩ a la salida.

## Resultados

- Punto de operación: colectores de Q1/Q2 −3.67 V (notas de armado ~−3.5),
  emisor de Q2 −1.29 V, base de Q3 −0.107 V, colector de Q3 −2.01 V;
  consumo 1.07 mA.
- Pequeña señal: 43 dB (Fuzz al máximo, Tone al medio, 1 kHz); con el Fuzz
  al mínimo, 31 dB.
- El circuito satura Q3 por completo desde ~3 mV de entrada: la salida es
  casi cuadrada y su nivel casi no depende de la entrada (50-75 mVrms con
  Tone al medio). Tone cambia ~8 dB de nivel entre extremos.
- La etapa 1 recorta con señal de guitarra (c12 entre −8.7 y −1.0 V con
  1 V) y el emisor de Q2 se corre hacia tierra (−0.90 V) porque en
  saturación la corriente de base carga C1.
- Tras cortar la señal, Q3 queda saturado ~30 ms (C2 se descarga por D1 y
  la base).
