#!/bin/bash
# 使い方: render_check.sh <作業フォルダ (無ければ画素の照合だけ)> <出力フォルダ>
set -eu
cd "$(dirname "$0")/../.."; W=${1:-}; O=$2; mkdir -p "$O"
for f in fl_swf fl_player fl_mix; do cc -std=gnu11 -O2 -Wno-misleading-indentation -c flash/$f.c -o "$O/$f.o" & done; wait
mkdir -p "$O/src"; cp flash/tests/render_check.swift "$O/src/main.swift"
swiftc -O -import-objc-header flash/tests/bridge.h -I flash "$O/src/main.swift" ios/App/FlashRenderer.swift "$O"/fl_*.o -lz -o "$O/render_check"
python3 flash/tests/make_swf.py "$O/t.swf" "$O/t.txt"
"$O/render_check" pixels "$O/t.swf" "$O/t.txt"
[ -z "$W" ] && exit 0
"$O/render_check" game "$W/fz1" flatcheez.swf 97 125 24
for m in main1 main2 main3 main4 main5 sayaka sekiguchi boot; do "$O/render_check" game "$W/fz2" $m.swf 61 40 2; done
