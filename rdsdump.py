#!/usr/bin/env python3
"""Dump raw RDS reads from /dev/fm while tuned."""
import os, sys, time, ctypes as C
sys.path.insert(0, "/home/furios")
import fm as F

freq = int(sys.argv[1]) if len(sys.argv) > 1 else 10030
fd = os.open("/dev/fm", os.O_RDWR)
for _ in range(5):
    p = F.TuneParm(band=F.BAND_UE, space=F.SPACE_100K, hilo=0, deemphasis=1, freq=freq)
    F.ioctl(fd, F.IOC_POWERUP, p)
    st = C.c_uint32(0); F.ioctl(fd, F.IOC_ISPOWERED, st)
    if st.value:
        break
    time.sleep(1)
print("powered", st.value, "freq", freq / 100)
sup = C.c_int(0); F.ioctl(fd, F.IOC_RDS_SUP, sup)
print("rds support", sup.value)
on = C.c_uint16(1); F.ioctl(fd, F.IOC_RDS_ONOFF, on)
print("rds on")
t0 = time.time()
n = 0
while time.time() - t0 < 20 and n < 40:
    try:
        d = os.read(fd, 1024)
    except OSError as e:
        print("read err", e); break
    if d:
        n += 1
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in d)
        print(len(d), asc)
    else:
        time.sleep(0.05)
os.close(fd)
