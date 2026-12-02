#!/usr/bin/env python3
import sys, time, ctypes as C
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

e = R.FmEngine()
e.open()
e.start_rds()
t0 = time.time()
for f in range(8800, 9000, 10):
    e.tune(f)
print("10 tunes:", round(time.time() - t0, 2), "s")

t0 = time.time()
r = e.get_rssi()
print("rssi:", r, round(time.time() - t0, 3), "s")

for f in (9460, 10030):
    e.tune(f)
    time.sleep(0.3)
    t0 = time.time()
    pi, ps = e.wait_pi(3.0)
    print(f"{f/100}: PI={pi:04X} '{ps}' tras {round(time.time()-t0,2)}s")
e.close()
