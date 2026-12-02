#!/bin/sh
# fmbridge.sh <freq*100> [secs] -- FM (connsys I2S) -> UL2 capture -> DL1 playback -> codec
F=${1:-9460}
S=${2:-10}

amixer -c0 cset numid=60 1 >/dev/null 2>&1
amixer -c0 cset numid=74 1 >/dev/null 2>&1
amixer -c0 cset numid=429 1 >/dev/null 2>&1
echo "spk: $(amixer -c0 cget numid=429 | tail -1)"

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
arecord -D hw:0,11 -f S16_LE -r 48000 -c 2 -d "$S" 2>/dev/null \
  | aplay -D hw:0,0 -f S16_LE -r 48000 -c 2 -t raw - 2>&1
echo "bridge rc=$?"
wait $FM 2>/dev/null
