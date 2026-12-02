#!/usr/bin/env python3
"""Hardware seek test: power up (with retry) and seek across the band."""
import os, sys, time
sys.path.insert(0, "/home/furios")
import fm as F

fd = os.open("/dev/fm", os.O_RDWR)
for attempt in range(5):
    p = F.TuneParm(band=F.BAND_UE, space=F.SPACE_100K, hilo=0, deemphasis=1, freq=8750)
    F.ioctl(fd, F.IOC_POWERUP, p)
    st = F.C.c_uint32(0)
    F.ioctl(fd, F.IOC_ISPOWERED, st)
    print(f"powerup try{attempt} err={p.err} powered={st.value}", flush=True)
    if st.value:
        break
    time.sleep(1)

cur = 8760
seen = []
for i in range(25):
    s = F.SeekParm(band=F.BAND_UE, space=F.SPACE_100K, seekdir=0, seekth=0, freq=cur)
    try:
        F.ioctl(fd, F.IOC_SEEK, s)
    except OSError as e:
        print("seek err", e, flush=True)
        break
    print(f"seek {cur/100:.1f} -> {s.freq/100:.1f} err={s.err}", flush=True)
    if s.err != 0 or s.freq <= cur:
        break
    seen.append(s.freq)
    cur = s.freq + 10
    if cur > 10800:
        break
print("stations:", [f/100 for f in seen])
os.close(fd)
