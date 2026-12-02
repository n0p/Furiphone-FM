#!/usr/bin/env python3
import os, sys, time, ctypes as C
sys.path.insert(0, "/home/furios")
import fm as F

fd = os.open("/dev/fm", os.O_RDWR)
for _ in range(5):
    p = F.TuneParm(band=F.BAND_UE, space=F.SPACE_100K, hilo=0, deemphasis=1, freq=10030)
    F.ioctl(fd, F.IOC_POWERUP, p)
    st = C.c_uint32(0); F.ioctl(fd, F.IOC_ISPOWERED, st)
    if st.value: break
    time.sleep(1)
F.ioctl(fd, F.IOC_RDS_ONOFF, C.c_uint16(1))
blob = b""
t0 = time.time()
while time.time() - t0 < 25:
    d = os.read(fd, 688)
    if len(d) == 688:
        blob = d
        if b"radiomurcia" in d:
            break
print("len", len(blob))
for off in range(0, 688, 16):
    chunk = blob[off:off+16]
    asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
    print(f"{off:4d} {chunk.hex(' ')}  {asc}")
os.close(fd)
