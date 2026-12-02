#!/usr/bin/env python3
"""Sweep the band with the real audio-level meter used by the GUI."""
import os, sys, time
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

lo = int(sys.argv[1]) if len(sys.argv) > 1 else 8760
hi = int(sys.argv[2]) if len(sys.argv) > 2 else 10800
settle = float(sys.argv[3]) if len(sys.argv) > 3 else 0.22

e = R.FmEngine()
e.open()
e.start_audio()
time.sleep(2)
print("open ok, chip", hex(e.chip), flush=True)

res = {}
t0 = time.time()
for f in range(lo, hi + 1, 10):
    e.tune(f)
    time.sleep(settle)
    lv = e.get_level()
    res[f] = lv
    print(f"{f/100:6.1f} {lv:7.1f}", flush=True)
e.stop_audio()
e.close()
print("elapsed", round(time.time() - t0, 1), "s", flush=True)
vals = sorted(res.values())
print("median", vals[len(vals) // 2])
print("top:")
for f, lv in sorted(res.items(), key=lambda kv: -kv[1])[:20]:
    print(f"  {f/100:6.1f}  {lv:7.1f} dB")
