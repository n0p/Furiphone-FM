#!/bin/sh
# dump the sound node properties (dai links) from the live device tree
D=/proc/device-tree/sound
echo "== $D"
for p in "$D"/*; do
  n=$(basename "$p")
  case "$n" in
    name|phandle|compatible|linux,phandle) printf '%s = ' "$n"; tr -d '\0' < "$p"; echo ;;
  esac
done
echo "== dai-link nodes"
for d in "$D"/*dai-link* "$D"/*dailink*; do
  [ -d "$d" ] || continue
  echo "--- $(basename "$d")"
  for p in "$d"/*; do
    n=$(basename "$p")
    if [ -d "$p" ]; then continue; fi
    printf '  %s = ' "$n"
    if [ "$n" = "dai-format" ] || [ "$n" = "mclk-fs" ] || [ "$n" = "dai-tdm-slot-num" ] || [ "$n" = "dai-tdm-slot-width" ]; then
      od -An -tu4 "$p" | tr -s ' ' | head -1
    else
      tr -d '\0' < "$p"; echo
    fi
  done
done
