# Port notes — ZV-E10 II (ILCE-ZVE10M2) firmware 1.02

Port of the A6700 open gate (`ogfile2560_hs_s`) to the ZV-E10 II 1.02. Uniform shift per table type; every patch site verified — the stock bytes at the shifted offset match A6700 stock. Designs are in `tools/designs/`, the write engine is `tools/zve10ii_write.c`, the orchestrator is `tools/zve10ii_apply.py`.

## Result in brief

| Test | Result |
|---|---|
| XAVC HS 4K, 23.98p/25p, open gate | **Works** (confirmed with the full HS+S patch, 3:2 on screen) |
| XAVC S 4K, 23.98p/25p, open gate | **Crash** on switching to S (macroblock limit) |
| XAVC HS 4K, 50p, open gate | **Crash** (red screen — 50p not in the patch set) |

**Limit 1 (XAVC S):** H.264 Level 5.1 allows at most 36,864 macroblocks/frame. 3840 × 2560 = 38,400 → over the limit; the AVC hardware encoder crashes. Options: bump the AVC level byte to 6.0 if the encoder honours it; ship HEVC-only (current recommendation); or find and patch the AVC encoder limit check (involved, risky).

**Limit 2 (50p):** the design `ogfile2560_hs_s_zve10ii_v1` covers 23.98p and 25p only. `outsz`/`dmmwb`/`ogsq` move the whole pipeline to 3840 × 2560, but the 50p descriptors in av-cam.bin stay at 3840 × 2160 → mismatch → red screen → restart after ~480 ms. Open item: extend the design with the 50p descriptors.

## What was settled up front (no camera needed)

- **Service route identical to A6700.** `DeviceInfo.xml` byte-for-byte the A6700's.
- **Raw write buffer identical to A6700.** `DmmCfg.bin` memory id `0x43e` / key `0x57f`: stock unit 20,189,696 (6016 × 3356); parents `0x6fa` = 74,448,896 and `0x74d` = 81,788,928. Open-gate size 23,943,680 (6016 × 3980) fits both with the same headroom as the A6700 (the only difference is the group ids: `0x88`/`0x8c` here vs `0x8a`/`0x8e`). The ZV-E1 small-buffer crash does not apply.

## Static diff vs A6700 2.00 / FX30

Present in ZV-E10 II 1.02: S-Log pieces, de-squeeze, monitor-LUT, focus-breathing, All-Intra. Absent: the A6700's extra AI-AF subject models (insect/bird) — not in the firmware, so not merely menu-gated.

## Write mechanism

- **Coprocessor (dmmwb, ogsq, outsz):** BIONZ XR, AArch64, load base `0x108000`. `sen_dma_transfer` with direction 0 (read) / 1 (write). DMA buffer via `cam_dmm_alloc`, CPU access through `/dev/mem`.
- **av-cam.bin (ogfile):** main-processor memory at physical `AVCAM_PHYS = 0x401000000` (reserved physical from the kernel cmdline — the file is **not** memory-mapped on the ZV-E10 II, unlike the A6700). Access via `/dev/mem` mmap.
- **libmpr.so (ogfile):** running-process memory. Mapping address read from `/proc/self/maps`, then `pwrite64` via `/proc/self/mem`.
- **Transport:** Sony PMCA-RE service USB; `SET_FILE2` writes `/tmp/jiritsu/libJit.so`, whose `__attribute__((constructor))` runs on load. Max 100,000 bytes per transfer.

### libmpr.so mapping (ZV-E10 II)

```
7f6224d000-7f6250a000 r-xp 00000000  /usr/lib/libmpr.so   (code, 2.8 MB)
7f6251a000-7f62523000 r--p 002bd000  /usr/lib/libmpr.so   (rodata)
7f62523000-7f62592000 rw-p 002c6000  /usr/lib/libmpr.so   (data)
```

**10-digit hex addresses** here (not 12 as on the A6700) — see bug 3.

## Patch coverage — `ogfile2560_hs_s_zve10ii_v1`

- Framerates: **23.98p and 25p only.**
- HEVC descriptors: 12 (level byte 150, Level 5.0).
- AVC descriptors: 17 (level byte 51, Level 5.1) — these are the ones that overflow at 3840 × 2560.
- Shared: clip-format row 1 (`0x3a6450`), unit-type row 3 (`0x3a84c8`).
- libmpr.so AVC: MP4 height (`0x1fd690`), comb rows (`0x2a7f86`, `0x2a7fb6`).
- libmpr.so HEVC: MP4 height (`0x1fd6dc`), comb rows (`0x2a7ffe`, `0x2a802e`).

`ogfile_apply` = HS+S (101 av-cam spans + 6 libmpr spans). `ogfile_hs_apply` = HEVC only (50 av-cam spans + 3 libmpr spans) — the recommended build.

## Bugs fixed during bring-up

1. **USB reconnect timeout.** The camera often did not return as Mass Storage within 30 s after a service cycle. Fix in `zve10ii_apply.py`: reconnect timeout 30 → 60 s, 8 s USB settle wait, 4 s retry interval.
2. **`--step --skip-check` reconnect.** The first step without a prior service cycle waited for a reconnect that never came. Fix: `need_reconnect` flag; first step uses a direct connect.
3. **`find_mapping()` and 10-digit hex.** `/proc/self/maps` on the ZV-E10 II has 10-digit addresses (e.g. `7f6224d000`), not 12 as on the A6700; the old fixed-column parser checked the wrong character for permissions and missed libmpr.so. Fix: delimiter-based parsing, independent of address width. (Diagnosed with a maps-diagnostic library; result in `camera_private`, which is local and not published.)
4. **Service-mode switch timeout too short.** `wait_for_service_device()` waited 5 s; the ZV-E10 II often needed longer after several cycles. Fix: 30 s.
5. **`driver=none` after a cycle.** The camera appeared as Mass Storage but macOS did not load the mass-storage driver, so USB timed out. Fix: unplug/replug the cable (no battery pull — RAM patches stay).

## Open items

1. 50p descriptors missing from the design.
2. XAVC S (AVC) at 3840 × 2560 over the H.264 L5.1 macroblock limit.
3. USB reliability; step-by-step (`--step --skip-check`) is the most reliable path but needs manual waits.
4. No open-gate sample clip captured and analysed yet.
