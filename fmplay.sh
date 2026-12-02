#!/bin/sh
# fmplay.sh <freq*100> [secs] -- route FM audio to the codec output (speaker)
F=${1:-9460}
S=${2:-12}

# AFE path: CONNSYS_I2S -> HW gain 1 -> ADDA DL
for n in 185 186 297 316; do amixer -c0 cset numid=$n 1 >/dev/null 2>&1; done
amixer -c0 cget numid=433 | tail -2
amixer -c0 cset numid=429 1 >/dev/null 2>&1   # Ext_Speaker_Amp on
echo "spk amp: $(amixer -c0 cget numid=429 | tail -1)"

sudo -n python3 /home/furios/fm.py hold "$F" "$S" &
FM=$!
sleep 1.5
timeout "$S" aplay -D hw:0,22 -t raw -f S16_LE -r 48000 -c 2 /dev/zero
echo "aplay rc=$?"
wait $FM 2>/dev/null
