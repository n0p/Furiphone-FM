#!/usr/bin/env python3
import sys, time, ctypes as C
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R


class SMT(C.LittleEndianStructure):
    _fields_ = [("rssi", C.c_int), ("freq", C.c_ushort), ("valid", C.c_int)]


e = R.FmEngine()
e.open()
t0 = time.time()
rows = []
for f in range(R.FMIN, R.FMAX + 1, 10):
    s = SMT(freq=f)
    R.ioctl(e.fd, R._iowr(63), s)
    rows.append((f, s.rssi, s.valid))
print("sweep", round(time.time() - t0, 1), "s")
cand = [(f, r) for f, r, v in rows if v == 1 and r > -165]
print("valid=1 && rssi>-165:", len(cand))
print([(f / 100, r) for f, r in sorted(cand, key=lambda x: -x[1])])
print("valid=1 total:", sum(1 for _, _, v in rows if v))
e.close()
