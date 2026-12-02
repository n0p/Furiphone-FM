#!/usr/bin/env python3
"""Sweep the FM band in-process (single /dev/fm open) and dump RSSI/valid."""
import os, sys, time
sys.path.insert(0, "/home/furios")
import fm as F

fd = os.open("/dev/fm", os.O_RDWR)
p = F.TuneParm(band=F.BAND_UE, space=F.SPACE_100K, hilo=0, deemphasis=1, freq=8750)
F.ioctl(fd, F.IOC_POWERUP, p)
print("powerup err", p.err)

class SMT(F.C.LittleEndianStructure):
    _fields_ = [("rssi", F.C.c_int), ("freq", F.C.c_ushort), ("valid", F.C.c_int)]

rows = []
for f in range(8760, 10801, 10):
    t = F.TuneParm(band=F.BAND_UE, space=F.SPACE_100K, hilo=0, deemphasis=1, freq=f)
    F.ioctl(fd, F.IOC_TUNE, t)
    time.sleep(0.04)
    r = F.C.c_int(0)
    try:
        F.ioctl(fd, F.IOC_GETRSSI, r)
        rssi = r.value
    except OSError as e:
        rssi = 9999
    s = SMT(freq=f)
    try:
        F.ioctl(fd, F.IOC_SOFTMUTE, s)
        sm = (s.rssi, s.valid)
    except OSError as e:
        sm = ("err", str(e))
    rows.append((f, rssi, sm))
    print(f"{f/100:.1f},{rssi},{sm}", flush=True)

F.ioctl(fd, F.IOC_POWERDOWN, F.C.c_int(0))
os.close(fd)
