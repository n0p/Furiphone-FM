#!/bin/sh
# fmspk_test.sh <freq*100> [secs] -- play FM on the speaker and record the mic
F=${1:-9460}
S=${2:-10}

amixer -c0 cset numid=60 1 >/dev/null 2>&1
amixer -c0 cset numid=74 1 >/dev/null 2>&1
amixer -c0 cset numid=429 1 >/dev/null 2>&1

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
( arecord -D hw:0,11 -f S16_LE -r 48000 -c 2 -d "$S" 2>/dev/null | aplay -D hw:0,0 -f S16_LE -r 48000 -c 2 -t raw - >/dev/null 2>&1 ) &
BR=$!
sleep 0.5
arecord -D hw:0,10 -f S16_LE -r 48000 -c 2 -d "$S" /tmp/mic.wav 2>&1 | tail -2
wait $BR 2>/dev/null
wait $FM 2>/dev/null
ls -l /tmp/mic.wav
