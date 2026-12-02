#!/bin/sh
# fmcap.sh <freq*100> [secs] [out.wav] -- capture the FM hostless audio path
F=${1:-8750}
S=${2:-10}
OUT=${3:-/tmp/fm.wav}

for n in 185 186 297 316; do amixer -c0 cset numid=$n 1 >/dev/null 2>&1; done
echo "mixer: $(amixer -c0 cget numid=185 | tail -1)"

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
echo "--- aplay"
timeout "$S" aplay -D hw:0,22 -t raw -f S16_LE -r 48000 -c 2 /dev/zero &
AP=$!
sleep 0.5
echo "--- arecord"
arecord -D hw:0,22 -f S16_LE -r 48000 -c 2 -d "$S" "$OUT"
echo "arecord rc=$?"
wait $AP 2>/dev/null
wait $FM 2>/dev/null
ls -l "$OUT"
