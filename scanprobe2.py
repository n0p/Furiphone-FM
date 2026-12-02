#!/usr/bin/env python3
"""Standalone copy of the two-phase scan to validate detector logic."""
import sys, time
sys.path.insert(0, "/usr/local/lib/fmradio")
import fmradio as R

e = R.FmEngine()
e.open()
e.start_rds()
# fase 1
rssi = {}
t0 = time.time()
for f in range(R.FMIN, R.FMAX + 1, 10):
    e.tune(f)
    time.sleep(0.11)
    a = e.get_rssi()
    time.sleep(0.05)
    b = e.get_rssi()
    rssi[f] = max(a, b)
print("fase1", round(time.time() - t0, 1), "s", flush=True)
cands = [f for f, _ in sorted(rssi.items(), key=lambda kv: -kv[1])[:40]]
print("candidatas", [(f / 100) for f in sorted(cands)], flush=True)
# fase 2
found = []
t0 = time.time()
for f in sorted(cands):
    e.tune(f)
    pi, ps = e.wait_pi(0.75)
    if pi:
        found.append((f, pi, ps))
        print(f"  HIT {f/100:.1f} PI={pi:04X} '{ps}'", flush=True)
print("fase2", round(time.time() - t0, 1), "s")
print("total", len(found), [f/100 for f, _, _ in found])
e.close()
