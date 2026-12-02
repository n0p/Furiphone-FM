#!/usr/bin/env python3
"""¿Hasta dónde baja el chip? Prueba varias frecuencias y bandas."""
import os, sys, time, ctypes as C
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

fd = os.open("/dev/fm", os.O_RDWR)
p = R.TuneParm(band=R.BAND_UE, space=R.SPACE_100K, hilo=0, deemphasis=1, freq=9000)
R.ioctl(fd, R.IOC_POWERUP, p)
st = C.c_uint32(0)
R.ioctl(fd, R.IOC_ISPOWERED, st)
print("powered", st.value, flush=True)

for band in (1, 3, 4):
    for f in (6500, 6700, 7000, 7600, 8000, 8750):
        t = R.TuneParm(band=band, space=R.SPACE_100K, hilo=0, deemphasis=1, freq=f)
        try:
            R.ioctl(fd, R.IOC_TUNE, t)
            err = t.err
        except OSError as e:
            err = f"ioctl {e}"
        r = C.c_int(0)
        try:
            R.ioctl(fd, R.IOC_GETRSSI, r)
            rssi = r.value
        except OSError:
            rssi = None
        print(f"band={band} freq={f/100:6.2f} MHz  err={err}  rssi={rssi}", flush=True)
os.close(fd)
