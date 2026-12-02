#!/usr/bin/env python3
"""Compare station detectors at a handful of frequencies."""
import os, sys, time, ctypes as C
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

FREQS = [876, 880, 900, 913, 933, 946, 957, 1003, 1030, 1050, 1079]

e = R.FmEngine()
e.open()
e.start_rds()
for f100 in FREQS:
    f = f100 * 10
    e.tune(f)
    time.sleep(0.45)
    rssi = C.c_int(0)
    ms = C.c_uint16(0)
    try:
        R.ioctl(e.fd, R.IOC_GETRSSI, rssi)
        R.ioctl(e.fd, 0xC008F50D, ms)  # GETMONOSTERO
    except OSError as ex:
        print("ioctl err", ex)
    lvl = e.get_level()
    # ventana RDS
    pi = 0
    t0 = time.time()
    while time.time() - t0 < 0.8 and not pi:
        d = os.read(e.fd, C.sizeof(R.Rds))
        if len(d) == C.sizeof(R.Rds):
            rr = R.Rds.from_buffer_copy(d)
            if rr.pi:
                pi = rr.pi
    print(f"{f/100:6.1f}  rssi={rssi.value:4d}  mono={ms.value}  lvl={lvl:6.1f}  PI={pi:04X}")
e.close()
