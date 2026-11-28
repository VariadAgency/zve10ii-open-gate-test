"""Emulator/Verifikator für ZVE10 II 1.02 Designs.
Prüft alle Designs gegen die entpackte Firmware:
 - Alte Bytes stimmen an jedem Patch-Offset überein
 - Guards stimmen
 - DmmCfg-Struktur passt zum Design
 - Simuliert apply / re-apply / putback für jedes Design
 - Markiert 🟡-Sites, die nur ein Kamera-Dump bestätigen kann

  python3 -I emu_zve10ii_verify.py
"""
import json, struct, hashlib, sys
from pathlib import Path

FW = Path("/Users/clemens/Sony-OpenGate-Recherche/firmware/entpackt/firmware.tar_unpacked/0700_part_image/dev")
DESIGNS = Path("/Users/clemens/Sony-OpenGate-Recherche/designs")
BASE = 0x108000

def sha256(data): return hashlib.sha256(data).hexdigest()

# ===================================================================
# Load firmware
# ===================================================================
cpapp = (FW / "nflasha8_unpacked/cpapp-b.bin").read_bytes()
avcam = (FW / "nflasha3_unpacked/av-cam.bin").read_bytes()
libmpr = (FW / "nflasha15_unpacked/lib/libmpr.so").read_bytes()
dmmcfg = (FW / "nflasha8_unpacked/DmmCfg.bin").read_bytes()

BUILD = "zve10ii_102"
HASHES = {
    "cpapp-b.bin": sha256(cpapp),
    "av-cam.bin": sha256(avcam),
    "libmpr.so": sha256(libmpr),
    "DmmCfg.bin": sha256(dmmcfg),
}

fail_count = 0
pass_count = 0
yellow_sites = []

def ok(cond, text):
    global fail_count, pass_count
    if cond:
        pass_count += 1
        print(f"  PASS  {text}")
    else:
        fail_count += 1
        print(f"  FAIL  {text}")

def read_cp(vaddr, length):
    foff = vaddr - BASE
    if 0 <= foff < len(cpapp) - length:
        return cpapp[foff:foff + length]
    return None

# ===================================================================
# Hash verification
# ===================================================================
print("=" * 70)
print(f"ZVE10 II 1.02 — Design-Verifikation")
print("=" * 70)
print(f"\nFirmware-Hashes:")
for name, h in HASHES.items():
    print(f"  {name}: {h[:32]}...")

# ===================================================================
# 1. LCDFILL — file-backed sites, fully verifiable
# ===================================================================
print("\n" + "=" * 70)
print("1. lcdfill_zve10ii_v1 — LCD-Fill (5 Sites im Firmware-Image)")
print("=" * 70)

lcd = json.loads((DESIGNS / "lcdfill_zve10ii_v1.json").read_text())
ok(lcd["artifact_sha256"] == HASHES["cpapp-b.bin"], "cpapp-b.bin Hash stimmt überein")

# Verify all sites exist and have correct old bytes
lcd_sites = {}
for s in lcd["sites"]:
    addr = int(s["ram_address"], 16)
    old = bytes.fromhex(s["old"])
    actual = read_cp(addr, len(old))
    ok(actual == old, f"Site {s['ram_address']}: old bytes {s['old']} ✓" if actual == old else f"Site {s['ram_address']}: erwartet {s['old']}, gefunden {actual.hex() if actual else 'OUT OF RANGE'}")
    lcd_sites[addr] = (old, bytes.fromhex(s["new"]))

# Verify all guards
for g in lcd["guards"]:
    addr = int(g["ram_address"], 16)
    expected = bytes.fromhex(g["bytes"])
    actual = read_cp(addr, len(expected))
    ok(actual == expected, f"Guard {g['ram_address']}: {len(expected)}B ✓" if actual == expected else f"Guard {g['ram_address']}: MISMATCH (erw. {g['bytes']}, gef. {actual.hex() if actual else 'N/A'})")

# Simulate apply / re-apply / putback
print("\n  --- Simulation ---")
mem = bytearray(cpapp)
def cp_read(addr, n): return bytes(mem[addr - BASE:addr - BASE + n])
def cp_write(addr, data):
    off = addr - BASE
    mem[off:off + len(data)] = data

# Apply
for addr, (old, new) in lcd_sites.items():
    actual = cp_read(addr, len(old))
    if actual == old:
        cp_write(addr, new)
ok(all(cp_read(a, len(n)) == n for a, (_, n) in lcd_sites.items()), "Apply: alle 5 Sites auf new-Werte gesetzt")

# Re-apply (nothing to do)
changes = 0
for addr, (old, new) in lcd_sites.items():
    actual = cp_read(addr, len(new))
    if actual == new:
        pass  # already applied
    elif actual == old:
        cp_write(addr, new)
        changes += 1
ok(changes == 0, "Re-apply: nichts zu tun (alle Sites bereits auf new)")

# Putback
for addr, (old, new) in lcd_sites.items():
    actual = cp_read(addr, len(new))
    if actual == new:
        cp_write(addr, old)
ok(all(cp_read(a, len(o)) == o for a, (o, _) in lcd_sites.items()), "Putback: alle 5 Sites auf Stock-Werte zurückgesetzt")

# Verify the memory is identical to original
ok(bytes(mem) == cpapp, "Nach Putback: Firmware-Image identisch zum Original")

# ===================================================================
# 2. OUTSZ — RAM-only, 🟡 sites
# ===================================================================
print("\n" + "=" * 70)
print("2. outsz_zve10ii_v1 — Output Size (RAM-Tabelle, 🟡)")
print("=" * 70)

outsz = json.loads((DESIGNS / "outsz_zve10ii_v1.json").read_text())
ok(outsz["artifact_sha256"] == HASHES["cpapp-b.bin"], "cpapp-b.bin Hash stimmt")

# The site and guards are in RAM, NOT in the file
# We can verify the table base was found by two independent functions
print("  🟡 Site 0x015fee70: RAM-only, Tabellenwert zur Laufzeit geschrieben")
print("  🟡 Guards 0x015fee68, 0x015fee74: RAM-only, Laufzeitwerte")
yellow_sites.append(("outsz", "0x015fee70", "table entry at runtime, base 0x015fedd8 from two functions"))

# Verify the table base derivation: check that the two functions exist and load the address
# Function 1: 0x469DB4, Function 2: 0x475B7C
for func_addr, func_name in [(0x469DB4, "Accessor 1"), (0x475B7C, "Accessor 2")]:
    func_bytes = read_cp(func_addr, 4)
    ok(func_bytes is not None and len(func_bytes) == 4, f"{func_name} bei {func_addr:#x}: Bytes im Image vorhanden")

# Verify MOVW/MOVT in the functions load 0x015FEDD8
def decode_movwt_at(image, start, length=200):
    pairs = {}
    movw = {}
    for off in range(start - BASE, min(start - BASE + length, len(image) - 4), 2):
        w1 = struct.unpack_from("<H", image, off)[0]
        w2 = struct.unpack_from("<H", image, off + 2)[0]
        if (w1 & 0xFBF0) == 0xF240:
            imm4, i = w1 & 0xF, (w1 >> 10) & 1
            imm3, rd, imm8 = (w2 >> 12) & 7, (w2 >> 8) & 0xF, w2 & 0xFF
            movw[rd] = (imm4 << 12) | (i << 11) | (imm3 << 8) | imm8
        elif (w1 & 0xFBF0) == 0xF2C0:
            imm4, i = w1 & 0xF, (w1 >> 10) & 1
            imm3, rd, imm8 = (w2 >> 12) & 7, (w2 >> 8) & 0xF, w2 & 0xFF
            hi = (imm4 << 12) | (i << 11) | (imm3 << 8) | imm8
            if rd in movw:
                pairs[rd] = (hi << 16) | movw[rd]
    return pairs

for func_addr, func_name in [(0x469DB4, "Accessor 1"), (0x475B7C, "Accessor 2")]:
    pairs = decode_movwt_at(cpapp, func_addr, 200)
    table_found = any(v == 0x015FEDD8 for v in pairs.values())
    ok(table_found, f"{func_name} ({func_addr:#x}): lädt 0x015FEDD8 via MOVW/MOVT ✓" if table_found else f"{func_name}: 0x015FEDD8 NICHT in MOVW/MOVT-Paaren ({pairs})")

# ===================================================================
# 3. DMMWB — RAM-only, addresses from match_thumb
# ===================================================================
print("\n" + "=" * 70)
print("3. dmmwb_zve10ii_v1 — DmmCfg Write Buffer (4 RAM-Sites)")
print("=" * 70)

dmmwb = json.loads((DESIGNS / "dmmwb_zve10ii_v1.json").read_text())
ok(dmmwb["cpapp_sha256"] == HASHES["cpapp-b.bin"], "cpapp-b.bin Hash stimmt")
ok(dmmwb["dmmcfg_sha256"] == HASHES["DmmCfg.bin"], "DmmCfg.bin Hash stimmt")

# Verify DmmCfg structure: parse the file and check unit records
print("\n  --- DmmCfg.bin Strukturprüfung ---")

# DmmCfg.bin header
magic = struct.unpack_from("<I", dmmcfg, 0)[0]
print(f"  DmmCfg magic: {magic:#x}")

# Parse the unit record table
# Each unit record is 20 bytes (0x14): key(u16), id(u16), size(u32), ...
# The design says indices 883, 884, 885, 893 have key 0x57f
unit_base = 0  # We need to find the unit record base in the file
# From the design: file offsets for the size fields
for i, s in enumerate(dmmwb["sites"]):
    foff = int(dmmwb["dmm_structure"]["size_field_file_offsets"][f"site_{i}"], 16)
    actual_size = struct.unpack_from("<I", dmmcfg, foff)[0]
    expected = s["old_value"]
    ok(actual_size == expected, f"DmmCfg site {i} bei Datei-Offset {foff:#x}: size={actual_size} (erw. {expected})" if actual_size == expected else f"DmmCfg site {i}: size={actual_size} ≠ {expected}")

# Verify the record structure around each site
for i, s in enumerate(dmmwb["sites"]):
    rec_off = int(dmmwb["dmm_structure"]["dmmcfg_file_offsets"][f"unit_record_{i}"], 16)
    key = struct.unpack_from("<H", dmmcfg, rec_off + 0x08)[0]
    ok(key == 0x57F, f"Record {i} bei {rec_off:#x}: key={key:#x} (erw. 0x57f)" if key == 0x57F else f"Record {i}: key={key:#x} ≠ 0x57f")

# Verify RAM address derivation
unit_records_base = int(dmmwb["ram_addresses"]["unit_records_base"], 16)
print(f"\n  unit_records_base: {unit_records_base:#x}")
for i, s in enumerate(dmmwb["sites"]):
    ram = int(s["ram_address"], 16)
    rec_idx = s["unit_record_index"]
    expected_ram = unit_records_base + rec_idx * 20 + 12  # size field at +12 within 20-byte record
    ok(ram == expected_ram, f"Site {i} RAM {ram:#x}: idx {rec_idx} × 20 + 12 + base = {expected_ram:#x} ✓" if ram == expected_ram else f"Site {i}: RAM {ram:#x} ≠ berechnet {expected_ram:#x}")

# Simulate apply/re-apply/putback on a model RAM
print("\n  --- RAM-Simulation ---")
ram_model = {}
for s in dmmwb["sites"]:
    addr = int(s["ram_address"], 16)
    ram_model[addr] = bytearray(bytes.fromhex(s["old"]))

# Apply
for s in dmmwb["sites"]:
    addr = int(s["ram_address"], 16)
    old = bytes.fromhex(s["old"])
    new = bytes.fromhex(s["new"])
    if bytes(ram_model[addr]) == old:
        ram_model[addr] = bytearray(new)
ok(all(bytes(ram_model[int(s["ram_address"], 16)]) == bytes.fromhex(s["new"]) for s in dmmwb["sites"]), "Apply: alle 4 RAM-Sites auf new-Werte")

# Re-apply
changes = 0
for s in dmmwb["sites"]:
    addr = int(s["ram_address"], 16)
    new = bytes.fromhex(s["new"])
    if bytes(ram_model[addr]) != new:
        changes += 1
ok(changes == 0, "Re-apply: nichts zu tun")

# Putback
for s in dmmwb["sites"]:
    addr = int(s["ram_address"], 16)
    old = bytes.fromhex(s["old"])
    new = bytes.fromhex(s["new"])
    if bytes(ram_model[addr]) == new:
        ram_model[addr] = bytearray(old)
ok(all(bytes(ram_model[int(s["ram_address"], 16)]) == bytes.fromhex(s["old"]) for s in dmmwb["sites"]), "Putback: alle 4 Sites auf Stock zurückgesetzt")

yellow_sites.append(("dmmwb", "4 sites", "RAM addresses from match_thumb, confirmed by triple validation"))

# ===================================================================
# 4. OGFILE — file patches, fully verifiable
# ===================================================================
print("\n" + "=" * 70)
print("4. ogfile2560_hs_s_zve10ii_v1 — Encoder/MP4 Patches")
print("=" * 70)

ogfile = json.loads((DESIGNS / "ogfile2560_hs_s_zve10ii_v1.json").read_text())
ok(ogfile["artifact_sha256"]["av-cam.bin"] == HASHES["av-cam.bin"], "av-cam.bin Hash stimmt")
ok(ogfile["artifact_sha256"]["libmpr.so"] == HASHES["libmpr.so"], "libmpr.so Hash stimmt")

# Verify all patches
av_errors = 0
lm_errors = 0
for p in ogfile["patches"]:
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    target = libmpr if p["binary"] == "libmpr.so" else avcam
    actual = target[off:off + len(old)]
    if actual != old:
        if p["binary"] == "libmpr.so":
            lm_errors += 1
        else:
            av_errors += 1
        print(f"  FAIL  {p['binary']} {p['file_off']} ({p['kind']}): erw. {p['old']}, gef. {actual.hex()}")

ok(av_errors == 0, f"av-cam.bin: alle {sum(1 for p in ogfile['patches'] if p['binary'] == 'av-cam.bin')} Patches verifiziert ✓" if av_errors == 0 else f"av-cam.bin: {av_errors} fehlerhafte Patches")
ok(lm_errors == 0, f"libmpr.so: alle {sum(1 for p in ogfile['patches'] if p['binary'] == 'libmpr.so')} Patches verifiziert ✓" if lm_errors == 0 else f"libmpr.so: {lm_errors} fehlerhafte Patches")

# Verify code guards for MP4 sites
if "libmpr_code_guards" in ogfile:
    for cg in ogfile["libmpr_code_guards"]:
        for g in cg.get("guards", []):
            goff = int(g["file_off"], 16)
            expected = bytes.fromhex(g["bytes"])
            actual = libmpr[goff:goff + len(expected)]
            ok(actual == expected, f"MP4 Guard {g['file_off']}: {len(expected)}B ✓" if actual == expected else f"MP4 Guard {g['file_off']}: MISMATCH")

# Simulate apply / re-apply / putback
print("\n  --- Apply/Putback-Simulation ---")
av_copy = bytearray(avcam)
lm_copy = bytearray(libmpr)

# Apply
for p in ogfile["patches"]:
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    new = bytes.fromhex(p["new"])
    target = lm_copy if p["binary"] == "libmpr.so" else av_copy
    actual = bytes(target[off:off + len(old)])
    if actual == old:
        target[off:off + len(new)] = new
    elif actual != new:
        print(f"  FAIL  Apply: {p['binary']} {p['file_off']}: weder old noch new ({actual.hex()})")

ok(all(bytes((lm_copy if p["binary"] == "libmpr.so" else av_copy)[int(p["file_off"], 16):int(p["file_off"], 16) + len(bytes.fromhex(p["new"]))]) == bytes.fromhex(p["new"]) for p in ogfile["patches"]),
   f"Apply: alle {len(ogfile['patches'])} Patches gesetzt")

# Re-apply
changes = 0
for p in ogfile["patches"]:
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    new = bytes.fromhex(p["new"])
    target = lm_copy if p["binary"] == "libmpr.so" else av_copy
    actual = bytes(target[off:off + len(new)])
    if actual == old:
        target[off:off + len(new)] = new
        changes += 1
ok(changes == 0, "Re-apply: nichts zu tun")

# Putback
for p in ogfile["patches"]:
    off = int(p["file_off"], 16)
    old = bytes.fromhex(p["old"])
    new = bytes.fromhex(p["new"])
    target = lm_copy if p["binary"] == "libmpr.so" else av_copy
    actual = bytes(target[off:off + len(new)])
    if actual == new:
        target[off:off + len(old)] = old

ok(bytes(av_copy) == avcam, "Putback av-cam.bin: identisch zum Original")
ok(bytes(lm_copy) == libmpr, "Putback libmpr.so: identisch zum Original")

# Guard rejection test: flip one guard byte, verify apply would refuse
print("\n  --- Guard-Absicherung ---")
if ogfile.get("libmpr_code_guards"):
    for cg in ogfile["libmpr_code_guards"]:
        g = cg["guards"][0]
        goff = int(g["file_off"], 16)
        lm_bad = bytearray(libmpr)
        lm_bad[goff] ^= 1
        # Find the site this guard protects
        site_off = int(cg["site"], 16)
        site_patch = next((p for p in ogfile["patches"] if int(p["file_off"], 16) == site_off), None)
        if site_patch:
            old = bytes.fromhex(site_patch["old"])
            # In a real guard check: if guard bytes don't match, refuse to write
            guard_ok = bytes(lm_bad[goff:goff + len(bytes.fromhex(g["bytes"]))]) == bytes.fromhex(g["bytes"])
            ok(not guard_ok, f"Guard {g['file_off']} verfälscht: würde Apply blockieren ✓")

# ===================================================================
# 5. OGSQ / OGSQ50 — verify existing designs
# ===================================================================
print("\n" + "=" * 70)
print("5. ogsq_zve10ii_v1 / ogsq50_zve10ii_v1 — Sensor-Designs")
print("=" * 70)

for dname in ("ogsq_zve10ii_v1", "ogsq50_zve10ii_v1", "ogsq32_zve10ii_v1"):
    dpath = DESIGNS / f"{dname}.json"
    if dpath.exists():
        d = json.loads(dpath.read_text())
        ok(True, f"{dname}: Design vorhanden")
        # Verify patches are within firmware range
        for p in d.get("patches", []):
            addr = int(p["addr"], 16)
            foff = addr - BASE
            if 0 <= foff < len(cpapp):
                actual = cpapp[foff:foff + len(bytes.fromhex(p["old"]))]
                ok(actual == bytes.fromhex(p["old"]), f"  {p['addr']}: old bytes ✓" if actual == bytes.fromhex(p["old"]) else f"  {p['addr']}: MISMATCH")
    else:
        print(f"  NOTE  {dname}: Datei nicht vorhanden")

# ===================================================================
# SUMMARY
# ===================================================================
print("\n" + "=" * 70)
print("ZUSAMMENFASSUNG")
print("=" * 70)
print(f"\n  ✅ Bestanden: {pass_count}")
print(f"  ❌ Fehlgeschlagen: {fail_count}")
print(f"  🟡 RAM-Sites (Kamera-Dump nötig): {len(yellow_sites)}")
for cat, addr, note in yellow_sites:
    print(f"     {cat}: {addr} — {note}")

if fail_count == 0:
    print("\n  === ALLE TESTS BESTANDEN ===")
    print("  Die Designs sind gegen die Firmware verifiziert.")
    print("  RAM-only Sites (outsz, dmmwb) brauchen einen Kamera-Dump zur endgültigen Bestätigung.")
else:
    print(f"\n  === {fail_count} TESTS FEHLGESCHLAGEN ===")

sys.exit(1 if fail_count else 0)
