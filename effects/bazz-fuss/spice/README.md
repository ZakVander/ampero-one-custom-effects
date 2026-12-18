# Bazz Fuss: referencia de ngspice

- `bazz_fuss.cir`: el circuito (sin fuente de entrada ni análisis).
- `diodos.lib`: modelo común del 1N914.
- `mpsa13.sub`: **no se versiona** (macromodelo de Symmetry/MODPEX, 1997, uso
  comercial restringido). Pegar aquí el `.SUBCKT MPSA13 1 2 3` de dos NPN con
  `.MODEL qmodel`, `q1model` y `dmodel` (IS=4.08583e-15, BF=61722.1, NF=0.85).
- `ref/caracterizacion.json`: lo genera `tools/bazz_ref.py`.
- `2n3904.sub`: **no se versiona** (por precaución, igual que el MPSA13).
  Subcircuito `.SUBCKT 2N3904 1 2 3` con `Q1 1 2 3 Q2N3904` y el
  `.MODEL Q2N3904` de Fairchild de la biblioteca eval.lib de PSpice
  (Is=6.734f, Bf=416.4, Ne=1.259, Ise=6.734f, Br=.7371, ...).
- `ref/caracterizacion_2n3904.json`: `tools/bazz_ref.py --device 2N3904`;
  de ahí `tools/bazz_fit.py --device 2N3904` escribe
  `../parametros_2n3904.json`.
