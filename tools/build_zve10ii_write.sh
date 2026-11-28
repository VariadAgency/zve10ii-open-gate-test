#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

CC="zig cc -target aarch64-linux-gnu"
CFLAGS="-O2 -nostdlib -shared -fPIC -Wno-unused-function -Wl,-s"
SRC="zve10ii_write.c"

build() {
    local step="$1" flag="$2" suffix="$3"
    local out_apply="libJit_zve10ii_${suffix}_apply.so"
    local out_put="libJit_zve10ii_${suffix}_putback.so"
    echo "  building $out_apply ..."
    $CC $CFLAGS -D${flag} -DPUTBACK=0 -o "$out_apply" "$SRC"
    echo "  building $out_put ..."
    $CC $CFLAGS -D${flag} -DPUTBACK=1 -o "$out_put" "$SRC"
    echo "  $step: $(wc -c < "$out_apply") bytes apply, $(wc -c < "$out_put") bytes putback"
}

echo "=== Building ZVE10 II write libraries ==="
build "dmmwb"   "STEP_DMMWB"   "dmmwb"
build "ogsq"    "STEP_OGSQ"    "ogsq"
build "outsz"   "STEP_OUTSZ"   "outsz"
build "ogfile"  "STEP_OGFILE"  "ogfile"
build "ogfile_hs" "STEP_OGFILE_HS" "ogfile_hs"
build "ogfile_hs50" "STEP_OGFILE_HS50" "ogfile_hs50"
build "ogfile_s2448" "STEP_OGFILE_S2448" "ogfile_s2448"
build "ogfile_2448u" "STEP_OGFILE_2448U" "ogfile_2448u"
build "outsz2448" "STEP_OUTSZ2448" "outsz2448"
build "ogfilesi" "STEP_OGFILESI" "ogfilesi"
build "lcdfill" "STEP_LCDFILL" "lcdfill"
# ogsq50 is the PAL variant, build separately if needed
build "ogsq50"  "STEP_OGSQ50"  "ogsq50"
# ogsq32 is the EXACT 3:2 window (5952x3968) replacing ogsq to fix the bottom-edge defect
build "ogsq32"  "STEP_OGSQ32"  "ogsq32"

echo ""
echo "=== SHA-256 of all write libraries ==="
shasum -a 256 libJit_zve10ii_*_apply.so libJit_zve10ii_*_putback.so

echo ""
echo "=== Done ==="
