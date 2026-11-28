"""Generate C write headers for ZVE10 II from the design JSON files.

Outputs one header per design, plus one for the main-processor (ogfile) step.
Run: python3 gen_zve10ii_write.py
"""
import json, hashlib, struct, sys
from pathlib import Path

DESIGNS = Path(__file__).resolve().parent / "designs"
if not DESIGNS.is_dir():
    DESIGNS = Path(__file__).resolve().parent.parent / "designs"
OUT = Path(__file__).resolve().parent
FW = Path(__file__).resolve().parent.parent / "firmware" / "entpackt" / "firmware.tar_unpacked" / "0700_part_image" / "dev"

def hexarr(bs):
    return ", ".join("0x%02x" % b for b in bs)

def emit_words(name, design, out):
    """Level 16/17 header: struct ram_word[] + struct ram_guard[]."""
    lines = []
    lines.append('/* generated from %s */' % design['design'])
    lines.append('#define WORDS_DESIGN "%s"' % design['design'])
    lines.append('#define WORDS_LABEL "%s"' % design.get('title', design['design'])[:80])
    lines.append('')
    lines.append('struct ram_word { unsigned int address; unsigned char stock[4]; unsigned char changed[4]; };')
    lines.append('static const struct ram_word ram_words[] = {')
    for s in design['sites']:
        addr = int(s['ram_address'], 16)
        old_b = bytes.fromhex(s['old'])
        new_b = bytes.fromhex(s['new'])
        assert len(old_b) == 4 and len(new_b) == 4, "word must be 4 bytes"
        lines.append('  { 0x%08xU, { %s }, { %s } },' % (addr, hexarr(old_b), hexarr(new_b)))
    lines.append('};')
    lines.append('')
    lines.append('struct ram_guard { unsigned int address; unsigned int len; unsigned char bytes[16]; };')
    guards = design.get('guards', [])
    if guards:
        lines.append('static const struct ram_guard ram_guards[] = {')
        for g in guards:
            addr = int(g['ram_address'], 16)
            bs = bytes.fromhex(g['bytes'])
            assert len(bs) <= 16, "guard too long"
            padded = bs + b'\x00' * (16 - len(bs))
            lines.append('  { 0x%08xU, %dU, { %s } },' % (addr, len(bs), hexarr(padded)))
        lines.append('};')
    else:
        lines.append('static const struct ram_guard ram_guards[] = {};')
    lines.append('#define N_WORDS %d' % len(design['sites']))
    lines.append('#define N_GUARDS %d' % len(guards))
    out.write_text('\n'.join(lines) + '\n')
    print("  wrote %s (%d words, %d guards)" % (out.name, len(design['sites']), len(guards)))

def emit_dmm(name, design, out):
    """DMM header for level 13/14."""
    lines = []
    lines.append('/* generated from %s */' % design['design'])
    lines.append('#define DMM_DESIGN "%s"' % design['design'])
    lines.append('')
    lines.append('struct dmm_site { unsigned int address; unsigned char stock[4]; unsigned char changed[4]; };')
    lines.append('static const struct dmm_site dmm_sites[] = {')
    for s in design['sites']:
        addr = int(s['ram_address'], 16)
        old_b = bytes.fromhex(s['old'])
        new_b = bytes.fromhex(s['new'])
        lines.append('  { 0x%08xU, { %s }, { %s } },' % (addr, hexarr(old_b), hexarr(new_b)))
    lines.append('};')
    lines.append('#define N_DMM_SITES %d' % len(design['sites']))
    ra = design.get('ram_addresses', {})
    lines.append('#define DMM_G_WS 0x%sUL' % ra.get('G_WS', '0').lstrip('0x'))
    lines.append('#define DMM_G_UNITS 0x%sUL' % ra.get('G_UNITS', '0').lstrip('0x'))
    out.write_text('\n'.join(lines) + '\n')
    print("  wrote %s (%d sites)" % (out.name, len(design['sites'])))

def emit_sensor(name, design, out):
    """Sensor header: cells + records."""
    lines = []
    lines.append('/* generated from %s */' % design['design'])
    lines.append('#define SENSOR_DESIGN "%s"' % design['design'])
    lines.append('#define SENSOR_LABEL "%s"' % design.get('title', design['design'])[:80])
    lines.append('')
    cells = [p for p in design['patches'] if p['kind'] == 'S']
    records = [p for p in design['patches'] if p['kind'] == 'R']
    lines.append('struct sensor_cell { unsigned int address; unsigned char stock[4]; unsigned char changed[4]; unsigned int len; };')
    lines.append('static const struct sensor_cell sensor_cells[] = {')
    for c in cells:
        addr = int(c['addr'], 16)
        old_b = bytes.fromhex(c['old'])
        new_b = bytes.fromhex(c['new'])
        padded_old = old_b + b'\x00' * (4 - len(old_b))
        padded_new = new_b + b'\x00' * (4 - len(new_b))
        lines.append('  { 0x%08xU, { %s }, { %s }, %dU },' % (addr, hexarr(padded_old), hexarr(padded_new), len(old_b)))
    lines.append('};')
    lines.append('#define N_CELLS %d' % len(cells))
    lines.append('')
    lines.append('#define N_RECORDS %d' % len(records))
    for i, r in enumerate(records):
        addr = int(r['addr'], 16)
        old_b = bytes.fromhex(r['old'])
        new_b = bytes.fromhex(r['new'])
        assert len(old_b) == len(new_b)
        lines.append('#define REC_%d_ADDR 0x%08xU' % (i, addr))
        lines.append('#define REC_%d_LEN %dU' % (i, len(old_b)))
        lines.append('static const unsigned char rec_%d_stock[] = { %s };' % (i, hexarr(old_b)))
        lines.append('static const unsigned char rec_%d_target[] = { %s };' % (i, hexarr(new_b)))
    out.write_text('\n'.join(lines) + '\n')
    print("  wrote %s (%d cells, %d records)" % (out.name, len(cells), len(records)))

def emit_mp(name, design, out):
    """Main-processor header for level 19/20: av-cam.bin + libmpr.so."""
    lines = []
    lines.append('/* generated from %s */' % design['design'])
    lines.append('#define MP_DESIGN "%s"' % design['design'])
    lines.append('')
    av_patches = [(int(p['file_off'], 16), bytes.fromhex(p['old']), bytes.fromhex(p['new'])) for p in design['patches'] if p['binary'] == 'av-cam.bin']
    lm_patches = [(int(p['file_off'], 16), bytes.fromhex(p['old']), bytes.fromhex(p['new'])) for p in design['patches'] if p['binary'] == 'libmpr.so']
    def merge_spans(patches):
        if not patches: return []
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
                old_ext[rel:rel+len(ol)] = ol
                new_ext[rel:rel+len(nw)] = nw
                old = bytes(old_ext)
                new = bytes(new_ext)
            else:
                spans.append((off, old, new))
                off, old, new = o, ol, nw
        spans.append((off, old, new))
        return spans

    av_spans = merge_spans(av_patches)
    lm_spans = merge_spans(lm_patches)

    assert all(len(s) <= 16 and len(t) <= 16 for _, s, t in av_spans), "av span too long for struct"
    assert all(len(s) <= 16 and len(t) <= 16 for _, s, t in lm_spans), "lm span too long for struct"

    lines.append('struct mp_site { unsigned int off; unsigned char len; unsigned char kind; unsigned char stock[16]; unsigned char changed[16]; };')
    lines.append('/* kind: 0 = guard (stock only, refuse if different), 1 = site (apply/putback) */')
    lines.append('')

    # av-cam.bin spans — emit as sites (kind=1) with guards where appropriate
    # For now: all patches are sites
    av_first = av_spans[0][0] if av_spans else 0
    av_last_end = max(o + len(s) for o, s, _ in av_spans) if av_spans else 0
    av_first_page = av_first & ~0xFFF
    av_bytes = ((av_last_end - av_first_page + 0xFFF) & ~0xFFF)

    lines.append('#define AVCAM_PHYS 0x401000000UL')
    lines.append('#define MP_AV_FIRST 0x%xU' % av_first_page)
    lines.append('#define MP_AV_BYTES 0x%xU' % av_bytes)
    lines.append('#define MP_LIB "/libmpr.so"')
    lines.append('')

    # Build av guard: SHA-256 of the whole ogfile region
    # Read av-cam.bin from firmware
    avcam_path = FW / "nflasha3_unpacked" / "av-cam.bin"
    if avcam_path.is_file():
        avcam = avcam_path.read_bytes()
        region = avcam[av_first:av_last_end]
        guard_sha = hashlib.sha256(region).digest()
        lines.append('/* guard: SHA-256 of the av-cam region 0x%x..0x%x (%d bytes) */' % (av_first, av_last_end, len(region)))
        # We add the guard as a comment; the actual guard is the per-span stock comparison
    lines.append('')

    lines.append('static const struct mp_site mp_av[] = {')
    for off, stock, target in av_spans:
        padded_s = stock + b'\x00' * (16 - len(stock))
        padded_t = target + b'\x00' * (16 - len(target))
        lines.append('  { 0x%08xU, %d, 1, { %s }, { %s } },' % (off, len(stock), hexarr(padded_s), hexarr(padded_t)))
    lines.append('};')
    lines.append('#define N_AV %d' % len(av_spans))
    lines.append('')

    lines.append('static const struct mp_site mp_lm[] = {')
    for off, stock, target in lm_spans:
        padded_s = stock + b'\x00' * (16 - len(stock))
        padded_t = target + b'\x00' * (16 - len(target))
        lines.append('  { 0x%08xU, %d, 1, { %s }, { %s } },' % (off, len(stock), hexarr(padded_s), hexarr(padded_t)))
    lines.append('};')
    lines.append('#define N_LM %d' % len(lm_spans))
    out.write_text('\n'.join(lines) + '\n')
    print("  wrote %s (%d av spans, %d lm spans, AV range 0x%x..0x%x)" % (out.name, len(av_spans), len(lm_spans), av_first_page, av_first_page + av_bytes))

def main():
    for name in ("outsz_zve10ii_v1", "lcdfill_zve10ii_v1"):
        d = json.load((DESIGNS / (name + ".json")).open())
        emit_words(name, d, OUT / ("write_%s.h" % name))

    d = json.load((DESIGNS / "dmmwb_zve10ii_v1.json").open())
    emit_dmm("dmmwb_zve10ii_v1", d, OUT / "write_dmmwb_zve10ii_v1.h")

    for name in ("ogsq_zve10ii_v1", "ogsq50_zve10ii_v1", "ogsq32_zve10ii_v1"):
        d = json.load((DESIGNS / (name + ".json")).open())
        emit_sensor(name, d, OUT / ("write_%s.h" % name))

    d = json.load((DESIGNS / "ogfile2560_hs_s_zve10ii_v1.json").open())
    emit_mp("ogfile2560_hs_s_zve10ii_v1", d, OUT / "write_ogfile2560_hs_s_zve10ii_v1.h")

if __name__ == "__main__":
    main()
