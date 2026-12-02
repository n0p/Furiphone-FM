#!/bin/sh
# fmcap2.sh <freq*100> [secs] [out.wav]
# Captures FM audio through the AFE: CONNSYS_I2S -> UL2 memif -> Capture_2 (hw:0,11)
F=${1:-9460}
S=${2:-8}
OUT=${3:-/tmp/fm2.wav}
R=${R:-48000}

amixer -c0 cset numid=60 1 >/dev/null 2>&1    # UL2_CH1 <- CONNSYS_I2S_CH1
amixer -c0 cset numid=74 1 >/dev/null 2>&1    # UL2_CH2 <- CONNSYS_I2S_CH2
echo "ul2 ch1: $(amixer -c0 cget numid=60 | tail -1)"

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
arecord -D hw:0,11 -f S16_LE -r "$R" -c 2 -d "$S" "$OUT"
echo "arecord rc=$?"
wait $FM 2>/dev/null
ls -l "$OUT"
