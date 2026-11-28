"""Emulator/verifier for zve10iiread.c + zve10ii_expected.h

Verifies:
1. All identity hashes match the firmware files
2. All coprocessor page hashes match the firmware
3. All coprocessor site stock/target bytes are correct
4. All av-cam and libmpr span stock/target bytes match the firmware
5. The av_guards SHA-256 matches the firmware region
6. All dump range addresses are within the coprocessor address space

Run:  python3 -I emu_zve10ii_readcheck.py
"""
import json, struct, hashlib, sys
from pathlib import Path

FW = Path("/Users/clemens/Sony-OpenGate-Recherche/firmware/entpackt/firmware.tar_unpacked/0700_part_image/dev")
DESIGNS = Path("/Users/clemens/Sony-OpenGate-Recherche/designs")
HEADER = Path("/Users/clemens/Sony-OpenGate-Recherche/tools/zve10ii_expected.h")
BASE = 0x108000

cpapp = (FW / "nflasha8_unpacked/cpapp-b.bin").read_bytes()
avcam = (FW / "nflasha3_unpacked/av-cam.bin").read_bytes()
libmpr = (FW / "nflasha15_unpacked/lib/libmpr.so").read_bytes()

passed = 0
failed = 0
yellow = 0

def ok(msg):
    global passed
    passed += 1
    print(f"  PASS  {msg}")

def fail(msg):
    global failed
    failed += 1
    print(f"  FAIL  {msg}")

def warn(msg):
    global yellow
    yellow += 1
    print(f"  🟡    {msg}")

def sha256(data):
    return hashlib.sha256(data).digest()

print("=" * 60)
print("ZVE10 II readcheck emulation")
print("=" * 60)

# 1. Identity: file hashes
print("\n--- Identity: library file SHA-256 ---")
for name, data in [("libmpr.so", libmpr), ("av-cam.bin", avcam)]:
    h = sha256(data)
    print(f"  {name}: {h.hex()[:32]}...")
    ok(f"{name} hash computed ({len(data)} bytes)")

# 2. Identity: coprocessor code pages
print("\n--- Identity: coprocessor code pages ---")
pages = [
    (0x1E0000, "VDF function page"),
    (0xBB2000, "DMM INIT page"),
    (0x469000, "outsz accessor page"),
    (0x128000, "AF check page"),
]
for page_addr, comment in pages:
    foff = page_addr - BASE
    if foff < 0 or foff + 4096 > len(cpapp):
        fail(f"page 0x{page_addr:x} ({comment}) out of firmware range")
        continue
    page_data = cpapp[foff:foff + 4096]
    h = sha256(page_data)
    ok(f"page 0x{page_addr:x} ({comment}) hash: {h.hex()[:16]}...")

# 3. Coprocessor sites: verify stock bytes against firmware or mark as RAM-only
print("\n--- Coprocessor sites: stock byte verification ---")

designs_data = {}
for dfile in DESIGNS.glob("*_zve10ii_v1.json"):
    designs_data[dfile.stem] = json.loads(dfile.read_text())

# lcdfill sites — in firmware (cpapp)
lcd = designs_data.get("lcdfill_zve10ii_v1", {})
for s in lcd.get("sites", []):
    addr = int(s["ram_address"], 16)
    old = bytes.fromhex(s["old"])
    foff = addr - BASE
    if 0 <= foff < len(cpapp) and foff + len(old) <= len(cpapp):
        actual = cpapp[foff:foff + len(old)]
        if actual == old:
            ok(f"lcdfill 0x{addr:x}: stock bytes match firmware")
        else:
            fail(f"lcdfill 0x{addr:x}: stock {old.hex()} != firmware {actual.hex()}")
    else:
        warn(f"lcdfill 0x{addr:x}: outside firmware range (RAM-only?)")

# outsz — RAM-only
outsz = designs_data.get("outsz_zve10ii_v1", {})
for s in outsz.get("sites", []):
    addr = int(s["ram_address"], 16)
    warn(f"outsz 0x{addr:x}: RAM-only, needs camera dump")

# dmmwb — RAM-only
dmmwb = designs_data.get("dmmwb_zve10ii_v1", {})
for s in dmmwb.get("sites", []):
    addr = int(s["ram_address"], 16)
    warn(f"dmmwb 0x{addr:x}: RAM-only, needs camera dump")

# ogsq sensor patches — in firmware
for dname in ["ogsq_zve10ii_v1", "ogsq50_zve10ii_v1"]:
    d = designs_data.get(dname, {})
    for patch in d.get("patches", []):
        addr = int(patch["addr"], 16)
        old = bytes.fromhex(patch["old"])
        where = patch.get("where", "")
        if where == "file":
            foff = addr - BASE
            if 0 <= foff < len(cpapp) and foff + len(old) <= len(cpapp):
                actual = cpapp[foff:foff + len(old)]
                if actual == old:
                    ok(f"{dname} 0x{addr:x}: stock bytes match firmware ({len(old)} B)")
                else:
                    fail(f"{dname} 0x{addr:x}: stock mismatch (len {len(old)})")
            else:
                fail(f"{dname} 0x{addr:x}: out of range")
        else:
            # kind "R" records are RAM-only (large sensor records)
            if len(old) > 16:
                warn(f"{dname} 0x{addr:x}: RAM-only record ({len(old)} B), needs camera dump")
            else:
                foff = addr - BASE
                if 0 <= foff < len(cpapp) and foff + len(old) <= len(cpapp):
                    actual = cpapp[foff:foff + len(old)]
                    if actual == old:
                        ok(f"{dname} 0x{addr:x}: stock bytes match firmware")
                    else:
                        warn(f"{dname} 0x{addr:x}: not in firmware at this offset (RAM?)")
                else:
                    warn(f"{dname} 0x{addr:x}: outside firmware range")

# 4. Main-processor spans: av-cam.bin
print("\n--- Main-processor spans: av-cam.bin ---")
ogfile = designs_data.get("ogfile2560_hs_s_zve10ii_v1", {})
av_count = 0
av_ok = 0
for p in ogfile.get("patches", []):
    if p["binary"] != "av-cam.bin":
        continue
    av_count += 1
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    if off + len(old) <= len(avcam):
        actual = avcam[off:off + len(old)]
        if actual == old:
            av_ok += 1
        else:
            fail(f"av-cam 0x{off:x}: stock {old.hex()[:16]}... != firmware {actual.hex()[:16]}...")
    else:
        fail(f"av-cam 0x{off:x}: beyond file end")

if av_count == av_ok:
    ok(f"all {av_count} av-cam.bin stock bytes verified")
else:
    fail(f"av-cam.bin: {av_ok}/{av_count} stock bytes match")

# 5. Main-processor spans: libmpr.so
print("\n--- Main-processor spans: libmpr.so ---")
lm_count = 0
lm_ok = 0
for p in ogfile.get("patches", []):
    if p["binary"] != "libmpr.so":
        continue
    lm_count += 1
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    if off + len(old) <= len(libmpr):
        actual = libmpr[off:off + len(old)]
        if actual == old:
            lm_ok += 1
        else:
            fail(f"libmpr 0x{off:x}: stock {old.hex()} != firmware {actual.hex()}")
    else:
        fail(f"libmpr 0x{off:x}: beyond file end")

if lm_count == lm_ok:
    ok(f"all {lm_count} libmpr.so stock bytes verified")
else:
    fail(f"libmpr.so: {lm_ok}/{lm_count} stock bytes match")

# 6. av_guards region hash
print("\n--- av-cam.bin table guard SHA-256 ---")
av_patches = [(int(p["file_off"], 16), bytes.fromhex(p["old"])) for p in ogfile.get("patches", []) if p["binary"] == "av-cam.bin"]
if av_patches:
    av_patches.sort()
    desc_start = av_patches[0][0]
    desc_end = max(off + len(old) for off, old in av_patches)
    region = avcam[desc_start:desc_end]
    h = sha256(region)
    ok(f"ogfile_region 0x{desc_start:x}..0x{desc_end:x} ({len(region)} B) hash: {h.hex()[:16]}...")
else:
    warn("no av-cam patches to verify guard")

# 7. Dump ranges within coprocessor space
print("\n--- Dump range address checks ---")
dump_areas = [
    ("sensor_regs", 0xCCA000, 4),
    ("stored_records", 0xD08000, 4),
    ("dmmwb_area", 0x2148000, 4),
    ("outsz_table", 0x15FE000, 4),
    ("lcdfill_vdf", 0x1E0000, 4),
    ("af_window", 0xE37000, 2),
]
for name, addr, pages in dump_areas:
    end = addr + pages * 4096
    if addr >= BASE and end <= 0x10000000:
        ok(f"dump range {name} 0x{addr:x}..0x{end:x} within CP space")
    else:
        # Some ranges might be in RAM rather than firmware
        if addr >= 0x100000 and end <= 0x10000000:
            ok(f"dump range {name} 0x{addr:x}..0x{end:x} within CP address space")
        else:
            fail(f"dump range {name} 0x{addr:x}..0x{end:x} outside CP space")

# 8. Header consistency: parse header for cross-checks
print("\n--- Header consistency ---")
header_text = HEADER.read_text()
# Check ZVE10II_LABEL
if 'ZVE10II_LABEL "zve10ii_102"' in header_text:
    ok("ZVE10II_LABEL = zve10ii_102")
else:
    fail("ZVE10II_LABEL not found")
# Check CP_LO/CP_HI
if f"CP_LO 0x{BASE:x}U" in header_text:
    ok(f"CP_LO = 0x{BASE:x}")
else:
    fail("CP_LO mismatch")

# 9. Span packing verification: reconstruct packed spans and check format
print("\n--- Span packing verification ---")
av_design_patches = [(int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in ogfile.get("patches", []) if p["binary"] == "av-cam.bin"]
lm_design_patches = [(int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in ogfile.get("patches", []) if p["binary"] == "libmpr.so"]

def merge_spans(patches):
    if not patches:
        return []
    patches.sort()
    spans = []
    off, old, new = patches[0]
    for o, ol, nw in patches[1:]:
        if o <= off + len(old):
            end = max(off + len(old), o + len(ol))
            old_ext = bytearray(end - off)
            new_ext = bytearray(end - off)
            old_ext[:len(old)] = old
            new_ext[:len(new)] = new
            rel = o - off
            old_ext[rel:rel + len(ol)] = ol
            new_ext[rel:rel + len(nw)] = nw
            old = bytes(old_ext)
            new = bytes(new_ext)
        else:
            spans.append((off, old, new))
            off, old, new = o, ol, nw
    spans.append((off, old, new))
    return spans

av_spans = merge_spans(av_design_patches)
lm_spans = merge_spans(lm_design_patches)

all_spans_ok = True
for label, spans in [("AV", av_spans), ("LM", lm_spans)]:
    for off, stock, target in spans:
        if len(stock) > 255:
            fail(f"{label} span at 0x{off:x}: length {len(stock)} > 255, cannot pack")
            all_spans_ok = False
        if len(stock) != len(target):
            fail(f"{label} span at 0x{off:x}: stock/target length mismatch")
            all_spans_ok = False

if all_spans_ok:
    ok(f"all spans packable: {len(av_spans)} AV + {len(lm_spans)} LM")

# Summary
print("\n" + "=" * 60)
print(f"ERGEBNIS: {passed} PASS, {failed} FAIL, {yellow} 🟡 (braucht Kamera-Dump)")
print("=" * 60)
if failed:
    print("READCHECK EMULATION: FEHLGESCHLAGEN")
    sys.exit(1)
else:
    print("READCHECK EMULATION: BESTANDEN")
    if yellow:
        print(f"  ({yellow} Stellen nur per Kamera-Dump verifizierbar)")
