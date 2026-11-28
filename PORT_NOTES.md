# Port notes — ZV-E10 II (ILCE-ZVE10M2) firmware 1.02

Port of the A6700 open gate to the ZV-E10 II 1.02. Uniform shift per table type; every patch site verified — the stock bytes at the shifted offset match A6700 stock. Designs in `tools/designs/`, write engine `tools/zve10ii_write.c`, orchestrator `tools/zve10ii_apply.py`.

## Result in brief

| Mode | Result |
|---|---|
| 4K 24p HEVC, exact 3:2 (`--exact32`) | **Clean, full 3840 × 2560**, confirmed on hardware with a sample clip |
| 4K 50p HEVC (`--path50`) | **Records** at 3840 × 2560; bottom-edge defect below ~line 2332 → post crop; 12 of 15 bitrate/chroma modes run |
| XAVC S-I 4K All-Intra (`--si`) | **Port built + emulated** (19/19 sites, 0 mismatch); proven possible by an A6700 contributor's clip; **untested on this camera — needs a V90 card** |
| Long-GOP XAVC S 4K | **Crash** (see limits) |
| Native 25p | Not present in the HEVC menu; absent from `appFw.so` |

## Settled up front (no camera needed)

- **Service route identical to A6700.** `DeviceInfo.xml` byte-for-byte the A6700's.
- **Raw write buffer identical to A6700.** `DmmCfg.bin` memory id `0x43e` / key `0x57f`: stock unit 20,189,696 (6016 × 3356); parents `0x6fa` = 74,448,896 and `0x74d` = 81,788,928. Open-gate size 23,943,680 (6016 × 3980) fits both with A6700 headroom. Only difference: group ids `0x88`/`0x8c` here vs `0x8a`/`0x8e`. No ZV-E1 small-buffer crash.

## Verified limits

- **Long-GOP XAVC S:** 3840 × 2560 = 38,400 macroblocks > the H.264 L5.1/L5.2 cap of 36,864. Beyond that, the long-GOP AVC encoder crashes with the open-gate sensor window in general — confirmed twice on hardware, including a fully consistent 2448-line build (`--s2448only`). Long-GOP AVC is out.
- **XAVC S-I (All-Intra) is the AVC exception.** An A6700 contributor's clip (C5114.MP4) shows S-I 4K open gate at 3840 × 2560, H.264 4:2:2 10-bit, fully decodable — the S-I encoder sets its own L6.x, so the macroblock cap doesn't bite, and intra-only avoids the long-GOP crash. Ported here (`--si`, `ogfilesi`, SHA 1eafa2b4): 19/19 sites, 0 mismatch, same S-I keys as the A6700 (105205/106/108/109), 4 descriptors + 12 profiles → 2560, core rows 1072 → 1280 (All-Intra dual-core), level not patched. **Needs a V90 card to select S-I and test on hardware** (this camera has V60 only). All-Intra runs hot → short clips.
- **Native 25p:** XAVC HS 4K offers only 24p / 50p / 100p. The 25p record mode is absent from `appFw.so` (no frame-rate enum, no record setting), so it cannot be unlocked — only a 50p clip in a 25p timeline.
- **100p / 120p:** likely a hardware readout limit; not built/tested.

## Solved problems (the hard parts)

### Exact 3:2 window with even PDAF blocks (`ogsq32`)

The first window (`ogsq`) let a phase-detect block bleed into the image (a magenta band) and did not fill 2560. Fixed with **`ogsq32`**: the exact 3:2 window 5952 × 3968, **82 even PDAF blocks** (not the odd 80 that produced the stray block), first row 94. Confirmed on hardware — full bottom edge to line 2556.

### 50p profile mapping (from the `libmpr.so` disassembly)

50p crashed on record because the encoder descriptors were at 2560 but the matching profile metadata stayed at 2160. Which profile belongs to which descriptor could **not** be cracked statically (a firmware-internal permutation). The **disassembly of the `MovieEncodeTable` logic in `libmpr.so`** gave the rule: directory `0x3d5778` → `didx`; `pidx = didx − 25` if `own(didx − 25) == key`, else `didx`; profile base `0x3d7058 + pidx·0x100`, height at `+0x06` / `+0x38` / `+0x8c`. Verified byte-exact on all 12/12 known 24/25p profiles → 12/15 50p profiles built byte-safe. The remaining 3 (profile keys 101801, 101819, 101503) are permutation cycles that can't be resolved byte-safe yet and crash; pick one of the other 12 modes.

### "Per-codec output size" disproven on hardware

The hypothesis that AVC and HEVC could carry different output heights (to fit XAVC S open gate at reduced height) was statically plausible but **disproven on the camera**: `outsz` forces one global 4K height, and AVC at a different height crashes.

## Write mechanism

- **Coprocessor (dmmwb, ogsq, outsz):** BIONZ XR, AArch64, load base `0x108000`. `sen_dma_transfer` direction 0 (read) / 1 (write). DMA buffer via `cam_dmm_alloc`, CPU access through `/dev/mem`.
- **av-cam.bin (ogfile):** main-processor memory at physical `AVCAM_PHYS = 0x401000000` (reserved physical from the kernel cmdline — the file is **not** memory-mapped on the ZV-E10 II, unlike the A6700). `/dev/mem` mmap.
- **libmpr.so (ogfile):** running-process memory. Mapping address from `/proc/self/maps`, then `pwrite64` via `/proc/self/mem`. Addresses here are **10-digit hex** (not 12 as on the A6700) — the original `find_mapping()` fixed-column parser missed libmpr.so; rewritten to delimiter-based parsing.

## USB bring-up fixes

Reconnect timeout 30 → 60 s + 8 s settle wait; service-switch timeout 5 → 30 s; `find_mapping()` for 10-digit addresses; `--step --skip-check` first-step direct connect; on `driver=none`, unplug/replug the cable (no battery pull — patches stay).

## Open items

1. **50p bottom edge** (valid to ~2332, not 2556). The exact-3:2 window for the 50p sensor mode `0x820` (`ogsq50_32`) is not buildable — no template, non-integer geometry, no stock reference to byte-verify. Workaround: crop ~228 px off the bottom in post → clean 3840 × 2332 (~1.65:1).
2. **50p: 3 modes crash** (profile keys 101801, 101819, 101503).
3. **Shutter-speed crash** (separate): change the shutter after apply, then record → red screen / crash, at 24p and 50p, any codec. Workaround: don't touch the shutter after apply. Cause not investigated.
4. XAVC S fundamentally blocked (AVC encoder + macroblock limit).

## Apply flags

All: `sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --hevc-only <FLAG>`

| Flag | Purpose | Steps | Usable |
|---|---|---|---|
| `--exact32` | 24p clean, full 3840 × 2560 | dmmwb → ogsq32 → outsz → ogfile_hs → lcdfill | ✅ |
| `--path50` | 50p, 3840 × 2560 (crop needed) | dmmwb → ogsq50 → outsz → ogfile_hs50 → lcdfill | ✅ (12/15 modes) |
| `--si` | XAVC S-I 4K All-Intra, 3840 × 2560 | dmmwb → ogsq32 → outsz → ogfilesi → lcdfill | 🟡 built+emulated, needs V90 to test |
| `--s2448` | long-GOP XAVC S attempt (HEVC 2560 + AVC 2448) | dmmwb → ogsq32 → outsz → ogfile_s2448 → lcdfill | ❌ crashes |
| `--s2448only` | XAVC S consistent (all 2448) | dmmwb → ogsq32 → outsz2448 → ogfile_2448u → lcdfill | ❌ crashes |

Before each apply: cold boot on the still position, set the format first. Each apply starts with a read-only check (VERDICT READY) and ends with a read-only dump.
