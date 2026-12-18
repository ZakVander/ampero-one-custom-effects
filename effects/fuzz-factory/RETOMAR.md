# Fuzz Factory: nota para retomar

Pausado el 2026-12-14. Rama `feature/fuzz-factory` (subida a origin).

## Estado

- Módulo del SHARC instalado en Sound Clone 4 (alg 89), en FX1 y FX2, con
  nombres en pantalla ("Fuzz Factory": Drive, Volume, Gate, Comp, Stab) y
  soporte en el Ampero Editor (`tools/editor_xml.py --fuzz`).
- Perillas Sound Clone: Gain=Drive, VOL=Volume, Bass=Gate, Middle=Comp,
  Treble=Stab.
- Firmwares (`build_firmware.py --fuzz`):
  - `work/patched/ampero_cfw_fuzz.bin`: tablas compactas 6x6x3x2, checksum
    0x6D.
  - `work/patched/ampero_cfw_fuzz_fina.bin`: tablas finas 9x9x5x2 en dos
    ranuras (88 y 89), checksum 0x96.
- Costo: ~1925 ciclos/muestra (meta <= 2000; libres ~5900 con cadena típica).
- Prueba en la pedalera: ver `descripcion.md`, "Prueba en la pedalera".

## Problema abierto: "no suena como los demos"

Diagnóstico con DI sintética (ngspice vs. modelo híbrido):

| Ajuste                                | ngspice  | modelo               |
|---------------------------------------|----------|----------------------|
| Todas las perillas a la derecha       | ~-64 dB  | -27 dB, brillante    |
| Gate 0 (Comp/Stab a la derecha)       | -64 dB   |                      |
| Gate 0.05                             | -38 dB   |                      |
| Gate 0.2                              | -18 dB   |                      |
| Gate 1                                | -3 dB    |                      |

- El modelo sigue razonablemente a ngspice en otros ajustes (nivel ±1 dB,
  bandas ±3 dB; -7 dB en 125-250 Hz con Gate en sputter).
- Sospecha: el **sentido del Gate** está invertido, o el **circuito de
  referencia** no es el del pedal real (etapa 2N3904 de la traza Rev 1.1,
  BR=2 del AC128). Quitar Q1 cambia mucho el sonido.

## Siguiente paso

1. Revisar los demos del pedal real y anotar:
   - ¿Con **todas las perillas a la derecha** suena fuerte y sin chillidos?
   - ¿En qué posición del **Gate** suena cortado o con sputter?
2. Según eso: invertir el Gate y/o revisar la referencia (quitar la etapa
   2N3904, BR del AC128). Hacerlo **antes** de cualquier solver con LUT.
3. Idea de LUT/método K: inviable directo (M=6 -> tabla 6D que depende de
   las perillas); viable un núcleo Q2+Q3 (M=4) con la tabla como semilla de
   Newton.

## Scripts del diagnóstico (perdidos, hay que reescribirlos)

Estaban en el scratchpad (`diag_fuzz.py`, `analyze.py`). Para rehacerlos:

- DI sintética Karplus-Strong de 8.4 s, pico 0.15 V.
- ngspice con fuente XSPICE filesource: `AG %v([gtr]) src`.
- 4 ajustes x 4 motores (ngspice, DK, híbrido float64, SHARC float32).
- Métricas con pasa-altos de 20 Hz (nivel RMS y bandas por octava).
- Pendiente: repetir con una DI real grabada desde la Ampero. Esta vez
  versionarlos en `tools/`.

## Limitaciones conocidas

- Tabla compacta imprecisa en los extremos: Gate/Comp cerca de la derecha
  (0 ohm) y Drive entre puntos de la grilla.
- Primer módulo con datos en SDRAM; la variante fina supera 0x6B50 bytes
  (usa `sharc_patch.merge_slots`).
- Fallan 3 pruebas viejas del híbrido: barrido de nivel (0.5,1,0), consistencia
  (1,1,0) y H9 (+3 %).

## Otro pendiente (rama `feature/pedal-lpf`)

Sin resultado: `ampero_cfw_lpf4o_z4.bin` (4.º orden 3.5 Hz, D=4, 0xBB) y
`ampero_cfw_lpf4o3_z4.bin` (3 Hz, D=4, 0x0B). Probar con curva exponencial y
el pedal quieto. Detalles en `docs/pedal-lpf.md` de esa rama.
