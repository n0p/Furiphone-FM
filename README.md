# FM Radio para FuriPhone FLX1

![FM Radio en el FuriPhone FLX1](docs/captura.png)

Recepción FM con el **chip de FM del combo de conectividad MediaTek MT6635
(CONNAC2x)**, vía `/dev/fm`. No usa el módem.

## Cómo funciona

```
MT6635 (I2S master, 32 kHz)
   └─> AFE "Connsys I2S" (slave + ASRC)  ──> memif UL2  ──> /dev/snd pcm Capture_2 (hw:0,11)
                                                         └─> arecord ─> paplay ─> altavoz/auriculares
```

* Sintonía **asíncrona**: la pantalla cambia al instante y el `TUNE` (0.7 s)
  corre en un hilo que descarta frecuencias intermedias.
* Control del chip: ioctls de `drivers/misc/mediatek/connectivity/fmradio`
  (`FM_IOCTL_POWERUP/TUNE/SOFT_MUTE_TUNE/RDS_ONOFF`, ABI `_IOWR(0xf5, …)`).
* RDS: el driver ya entrega el bloque `struct rds_t` (688 B) parseado en cada
  `read()`; PS en offset 248, RadioText en 290, PI en 24.
* Audio: el chip saca I2S por hardware; el AFE lo enruta al memif UL2 con los
  mixers `UL2_CH1/2 <- CONNSYS_I2S_CH1/2` (numid 60 y 74). PulseAudio
  (`module-audio-manager-card`) es el dueño del codec, así que se reproduce con
  `paplay`.

## Instalación en el teléfono

```
sudo install -d /usr/local/lib/fmradio
sudo install -m 755 fmradio.py /usr/local/lib/fmradio/fmradio.py
sudo install -m 755 fmradio-launcher /usr/local/bin/fmradio
sudo install -m 644 fmradio.desktop /usr/local/share/applications/fmradio.desktop
```

Regla udev para que el usuario `furios` (grupo `radio`) pueda abrir `/dev/fm`:

```
# /etc/udev/rules.d/99-mtk-fm.rules
KERNEL=="fm", GROUP="radio", MODE="0660"
```

## Uso

App "FM Radio" en el cajón de aplicaciones, o `fmradio` por SSH:

* pantalla **LCD de 7 segmentos** (estilo radio de los 90) con barra de nivel
  de señal a la izquierda y **5 dígitos** (paso de 10 kHz: 100.30)
* rango **65.00 – 108.00 MHz** (el chip acepta por debajo de 87.5; en España no
  hay emisoras ahí, pero se deja el rango completo)
* **flechas ▲/▼ encima y debajo de cada dígito**: suben/bajan ese dígito
  (10 kHz, 100 kHz, 1 MHz, 10 MHz) como en un dial mecánico, con acarreo
* ◀ / ▶ sintonizan ±0.1 MHz
* pestaña **Memorias**: la estrella guarda la emisora actual (con el nombre
  RDS), se puede renombrar/borrar y tocar una fila para sintonizarla
* selector de salida: **altavoz** (aunque haya auriculares puestos, que hacen
  de antena), auriculares, earpiece o Bluetooth. El altavoz se fuerza con
  `pactl set-sink-port audio-manager-output output-speaker` (el codec enciende
  entonces `Ext_Speaker_Amp`); los auriculares siguen conectados como antena.
* ⏹/▶ corta o reanuda el audio
* 🔍 barrido de banda (~40 s): soft-mute tune (52 ms/frecuencia) para
  candidatas + confirmación por RDS (PI) para descartar ruido
* volumen propio del stream (no toca el volumen del sistema)

## Herramientas de desarrollo

* `fm.py` — CLI mínima de ioctls (`powerup`, `tune`, `scan`, `rds`, `hwinfo`…)
* `fmcap2.sh` — captura el audio FM a WAV (verificación)
* `scanprobe2.py` — barrido de banda en dos fases, sin GUI
* `rdsraw.py` — volcado hex del bloque RDS para depurar offsets

## Pitfalls

* Cerrar `/dev/fm` apaga el chip (`fm_ops_release`); un powerup inmediato tras
  otro proceso puede fallar → reintentar o mantener un solo proceso vivo.
* `FM_IOCTL_SEEK` y `FM_IOCTL_SCAN` **no están implementados** en este kernel
  (caen en `default: -EPERM`). El barrido se hace con `FM_IOCTL_SOFT_MUTE_TUNE`
  + RDS.
* `tune` tarda ~0.7 s (calibración): un barrido de 205 frecuencias con `tune`
  son ~2.5 min; con soft-mute son ~11 s.
* El PCM hostless `Hostless_FM` (hw:0,22) no admite escrituras (`EFAULT`);
  el audio al altavoz va por captura + `paplay`.
* `paplay --raw` lee de stdin solo si **no** se pasa fichero (`-` falla).
