#!/bin/bash
# 使い方: check.sh <作業フォルダ (fz1, fz2 の親)> <出力フォルダ>
set -u
W=$(cd "$1" && pwd); mkdir -p "$2"; O=$(cd "$2" && pwd); cd "$(dirname "$0")/.."; mkdir -p "$O"; rm -f "$O"/*.txt
F=(-std=gnu11 -Wall -Wextra -Wno-misleading-indentation fl_swf.c fl_player.c fl_mix.c tests/check.c -lz)
cc -O2 -o "$O/check" "${F[@]}" & a=$!; cc -g -O1 -fsanitize=address,undefined -o "$O/check-asan" "${F[@]}" & b=$!
wait $a || exit 1; wait $b || exit 1
run() { local n=$1; shift; perl -e 'alarm 80; exec @ARGV' "$@" > "$O/$n.txt" 2>&1; echo "exit $?" >> "$O/$n.txt"; }
run d1 "$O/check" "$W/fz1" flatcheez.swf decode &
( for m in "$W"/fz2/*.swf; do run "d2-$(basename "$m" .swf)" "$O/check" "$W/fz2" "$(basename "$m")" decode; done ) &
for i in 1 2 3; do run s1-$i "$O/check" "$W/fz1" flatcheez.swf seek $i 30 & done
for m in main1 main2 main3 main4 main5 sayaka sekiguchi; do run "s2-$m" "$O/check" "$W/fz2" $m.swf seek 1 30 & done
for i in 1 2 3; do run "p1-$i" "$O/check" "$W/fz1" boot.swf play $i 60000 & run "p2-$i" "$O/check" "$W/fz2" boot.swf play $i 40000 & done
run a1 "$O/check-asan" "$W/fz1" boot.swf play 2 1200 &
run a2 "$O/check-asan" "$W/fz2" boot.swf play 2 1200 &
# セーブして開き直し、ロードで同じコマへ戻るか
save() { local n=$1; shift; "$O/check" "$@" | awk '/^main/{print $3, $4}' > "$O/$n.txt"; [ "$(uniq "$O/$n.txt" | wc -l)" -eq 1 ] && [ "$(wc -l < "$O/$n.txt")" -eq 2 ] && echo "save ok" >> "$O/$n.txt" || echo "exit SAVE FAILED" >> "$O/$n.txt"; }
save v1 "$W/fz1" boot.swf script w260 n40 c53,589 w10 c435,231 w10 c467,261 w10 c403,262 w10 p r w260 c400,492 w90 c701,382 w30 c392,220 w20 p &
save v2 "$W/fz2" boot.swf script w200 c706,407 w200 c559,598 w260 n3 w200 c400,70 w60 c400,332 w60 n30 w60 c240,598 w20 c391,571 w20 c472,571 w20 p r w200 c715,445 w60 c400,245 w200 p &
wait
cd "$O"; for i in d1* d2-* s1* s2-* p1-* p2-* a1* a2* v1* v2*; do echo "== $i"; head -c 2500 "$i" | grep -v "^boot.swf 800\|^exit 0" | head -30; done
