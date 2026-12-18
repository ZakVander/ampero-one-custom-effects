# Recuperación de la Ampero One (red de seguridad)

Antes de instalar cualquier firmware modificado hay que tener clara la ruta de
recuperación. Esto es lo confirmado hasta ahora (03/12/2026). Varias piezas
vienen de otros modelos o de fuentes no oficiales y están marcadas como tales.

## Conclusión práctica

**Existe un bootloader independiente.** Cuando la pedalera entra en modo de
actualización muestra una pantalla **"Firmware Update / Restore"** y se
presenta ante el PC como **otro dispositivo USB distinto** del modo normal
(llamado "bootloader device" / "update-mode device"). Ese modo **sobrevive a
un flasheo fallido de la aplicación**: si una actualización falla, se vuelve a
lanzar desde el editor hasta que la pedalera muestre la pantalla de
actualización.

Implicación para el proyecto: el archivo `.bin` oficial contiene la
**aplicación ARM + DSP + modelos + presets**, pero **no el bootloader**. Si
solo modificamos esas secciones y no tocamos el bootloader, siempre debería
quedar la vía de recuperación: volver a entrar en modo actualización y
reflashear el firmware oficial. Esto reduce (no elimina) el riesgo de dejar la
pedalera inservible.

## Cómo entrar al modo de actualización forzada

**Ampero One (confirmado, 04/12/2026):** instrucción oficial del propio editor
(`Resource/Ampero/Background/update_firmware_mp80_en.png`, en el instalador
V1.6.0):

1. Mantener pulsados el footswitch **"2"** (▶), el footswitch **"CTRL"** y
   la perilla **MENU/VALUE** (Main Knob).
2. Sin soltarlos, conectar la **alimentación** y después el **USB**.
3. Abrir Ampero Editor, pulsar **Update**, elegir el archivo y esperar.

Es el procedimiento normal de actualización de la One, no uno de emergencia:
el modo se decide al encender, antes de que corra la aplicación, así que no
depende del firmware de aplicación que esté instalado.

- Referencia de otros modelos: Ampero MP-100 usa "3" + "CTRL" + Main Knob;
  Ampero II Stomp (foro) usa 2.º + 3.er footswitch + Menu.

## Identificadores USB

- Código de fabricante USB observado: **`VID_84EF`** (compartido por
  Valeton/Hotone/Sonicake). PID no documentado para la One.
- Clase: dispositivo **USB-MIDI** (el editor habla por SysEx sobre USB-MIDI;
  ver `firmware-format.md`). En Windows 11 reciente se le asocia un driver
  MIDI nuevo en vez del genérico "USB Audio Device", lo que puede hacer que la
  actualización se quede en 0 %.

## Antes de cualquier prueba de flasheo

1. ~~Confirmar la combinación de botones~~ (hecho: 2 + CTRL + MENU/VALUE).
2. Tener a mano el firmware oficial V3.1 para reflashear.
3. Recordar que **actualizar borra los presets de usuario**: respaldar antes.
4. Flashear desde una **PC con Windows real** (ver abajo).

## Desde dónde se puede flashear (probado el 04/12/2026)

| Entorno | Resultado |
|---|---|
| Editor en Wine (Linux) | Se congela (23 %, 47 %). |
| VM Windows 11 (libvirt) con redirección USB de SPICE | No funciona: el host reinicia el dispositivo. |
| PC con Windows real | **Funciona** (cargó el parche `exp4`). |

En Wine, `dmesg` muestra `seq_midi: MIDI output buffer overrun` (se mitiga con
`/sys/module/snd_seq_midi/parameters/output_buffer_size=1048576`, no persiste)
y `usb 3-6: urb status -115`. En modo actualización (`84ef:0020`) los
endpoints bulk anuncian `wMaxPacketSize` de 64 (IN) y 256 (OUT), inválidos en
alta velocidad (deben ser 512). La redirección USB de una VM sigue pasando por
el xHCI de Linux, así que hereda el problema. Hipótesis: el xHCI de Linux no
tolera esos descriptores y el de Windows sí.

## Fuentes

- Proyecto de arreglo de drivers (no oficial, Windows 11):
  github.com/cesardamien/hotone-family-firmware-fix
- Hilo de foro Hotone (Ampero II Stomp, combinación de botones):
  community.hotoneaudio.com/forum/discussionDetail/?id=602
- Guía Sweetwater (driver en Windows 11).
