#!/usr/bin/env python3
"""Compara el audio recibido por debajo de 87.5 MHz con el de una emisora real."""
import os, sys, time, subprocess, struct, math
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

FREQS = [6500, 6700, 7000, 7600, 8000, 8800, 9290]

fd = os.open("/dev/fm", os.O_RDWR)
p = R.TuneParm(band=R.BAND_UE, space=R.SPACE_100K, hilo=0, deemphasis=1, freq=9290)
R.ioctl(fd, R.IOC_POWERUP, p)
time.sleep(0.5)

# arranca la captura del AFE una sola vez
amix = [["amixer", "-c0", "cset", f"numid={n}", "1"] for n in (60, 74)]
for c in amix:
    subprocess.run(c, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

for f in FREQS:
    t = R.TuneParm(band=R.BAND_UE, space=R.SPACE_100K, hilo=0, deemphasis=1, freq=f)
    R.ioctl(fd, R.IOC_TUNE, t)
    time.sleep(0.9)
    rec = subprocess.run(["arecord", "-q", "-D", "hw:0,11", "-f", "S16_LE",
                          "-r", "48000", "-c", "2", "-t", "raw", "-d", "2", "-"],
                         capture_output=True, timeout=10)
    d = rec.stdout
    n = len(d) // 2
    s = struct.unpack("<%dh" % n, d[:n * 2])
    rms = (sum(v * v for v in s) / max(n, 1)) ** 0.5 / 32768
    print(f"{f/100:6.2f} MHz  err={t.err}  rms={20*math.log10(rms) if rms>0 else -120:.1f} dB  bytes={len(d)}", flush=True)
os.close(fd)
