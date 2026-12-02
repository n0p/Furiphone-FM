#!/usr/bin/env python3
import sys, time, ctypes as C
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R


class SMT(C.LittleEndianStructure):
    _fields_ = [("rssi", C.c_int), ("freq", C.c_ushort), ("valid", C.c_int)]


e = R.FmEngine()
e.open()
# tiempo por llamada
t0 = time.time()
for f in range(8800, 9000, 10):
    s = SMT(freq=f)
    R.ioctl(e.fd, R._iowr(63), s)
print("10 softmute:", round(time.time() - t0, 2), "s")

for f100 in (876, 880, 900, 913, 946, 1003, 1050, 1079):
    s = SMT(freq=f100 * 10)
    t0 = time.time()
    R.ioctl(e.fd, R._iowr(63), s)
    dt = time.time() - t0
    print(f"{f100/10:6.1f} rssi={s.rssi:5d} valid={s.valid} ({dt*1000:.0f} ms)")
e.close()
