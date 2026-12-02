#!/bin/sh
# fmlive.sh <freq*100> [secs] -- live FM: connsys I2S -> UL2 -> PulseAudio sink
F=${1:-9460}
S=${2:-15}

amixer -c0 cset numid=60 1 >/dev/null 2>&1
amixer -c0 cset numid=74 1 >/dev/null 2>&1

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
arecord -D hw:0,11 -f S16_LE -r 48000 -c 2 -d "$S" 2>/dev/null \
  | paplay --raw --format=s16le --rate=48000 --channels=2
echo "live rc=$?"
wait $FM 2>/dev/null
