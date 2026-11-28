# ZV-E10 II open gate: test kit (firmware 1.02)

<p><b>Working, with limits (2026-11-28). A port of the ArcaneLantern A6700 open-gate kit to the Sony ZV-E10 II (ILCE-ZVE10M2) firmware 1.02.</b> Independent fork: it carries the A6700 kit's method — a read-only check before any write, one USB service session per step, patches only to the running camera's memory — re-derived against the ZV-E10 II's own 1.02 firmware. Nothing is flashed. A cold boot (battery out for 10 seconds) removes every change.</p>

> **Disclaimer.** Not affiliated with or endorsed by Sony. No Sony firmware or proprietary code is distributed here — only independently measured values and the authors' own programs. Personal, non-commercial interoperability research on hardware the author owns. Provided "as is", no warranty; **use entirely at your own risk** (possible malfunction, overheating, damage, lost clips, loss of warranty). See [DISCLAIMER.md](DISCLAIMER.md). Not legal advice.

## Status

**4K 24p is the finished, clean result:** full-frame 3:2, 3840 × 2560, HEVC, full bottom edge, no crash, confirmed on hardware with a sample clip. 4K 50p also records at the full 3840 × 2560, but has a bottom-edge defect and needs a small crop in post. XAVC S and native 25p are not usable (see limits). It is all a RAM patch over the USB service mode, reversible by a cold boot.

| Mode | Resolution | State |
|---|---|---|
| **XAVC HS 4K 24p HEVC** (`--exact32`) | 3840 × 2560, 23.976p | ✅ **clean, full**, hardware-confirmed |
| **XAVC HS 4K 50p HEVC** (`--path50`) | 3840 × 2560, 50p | ✅ records, **needs a bottom crop** (valid image to ~line 2332; 12 of 15 bitrate/chroma modes; avoid 4:2:2) |
| **XAVC S-I 4K All-Intra** (`--si`) | 3840 × 2560, 24/25p | 🟡 **port built + emulated** (19/19 sites, 0 mismatch). An A6700 contributor proved S-I open gate decodes clean at this window. **Not yet tested on this camera — needs a V90 card** (XAVC S-I won't select on V60). |

> **Card note:** this camera has only a V60 card on hand. XAVC HS and long-GOP XAVC S work on V60; **XAVC S-I needs V90**, so the S-I path is built but untested here. Long-GOP XAVC S open gate crashes (below).

### What does not work (verified)

| Case | Why |
|---|---|
| **Long-GOP XAVC S 4K** | 3840 × 2560 = 38,400 macroblocks > the H.264 L5.1 cap of 36,864, and the long-GOP AVC encoder crashes with the open-gate window in general — confirmed twice on hardware, even with a consistent 2448-line build. Not usable. (**S-I / All-Intra avoids this** — higher level, intra-only — see the mode table.) |
| **Native 25p** | XAVC HS 4K offers no 25p in the menu (only 24p / 50p / 100p). The record mode is absent from `appFw.so` (no frame-rate enum, no record setting), so it cannot be unlocked — only reached via a 50p clip in a 25p timeline. |
| **25p / 30p in HEVC** | These rates exist only in XAVC S (AVC), not in the HEVC path. |
| **100p / 120p** | Likely a hardware readout limit; not built or tested. |

Confirmed-on-hardware 4K open gate is a HEVC path. The one AVC route that should work is **S-I (All-Intra)**, which an A6700 contributor demonstrated decoding clean at 3840 × 2560 — built here as `--si`, pending a V90 card to test. Long-GOP AVC does not work.

### Known separate issue

**Shutter-speed crash:** changing the shutter speed after an apply and then recording gives a red screen / crash, at both 24p and 50p, independent of codec. Workaround: don't change the shutter speed after applying. Cause not yet investigated.

No Windows or Android launchers yet — macOS (Apple Silicon) only.

---

## What this kit is

The ZV-E10 II shares the A6700's 26 MP BSI APS-C sensor and BIONZ XR processor. Open gate reads the full sensor height and records 3:2 (3840 × 2560) instead of the 16:9 crop. Two things that usually block a port are settled:

- **Service route — identical to the A6700.** `DeviceInfo.xml` is byte-for-byte the A6700's. The read-only check confirms the camera as `ILCE-ZVE10M2` / `1.02` and reads every patch site before any write.
- **Raw write buffer — identical to the A6700.** In `DmmCfg.bin` the stock unit (20,189,696 bytes) and both parents map over 1:1 with the same headroom; the open-gate size (23,943,680) fits. So the ZV-E1 small-buffer crash does not apply.

Everything else — sensor window, output-size table, encoder descriptors, MP4 header height, rear-screen fit — was re-derived against 1.02. Full technical notes and the solved problems (the exact 3:2 window with even PDAF blocks, the 50p profile-mapping from the `libmpr.so` disassembly, and what was disproven on hardware) are in [`PORT_NOTES.md`](PORT_NOTES.md).

## The apply sequence

`check (VERDICT READY) → dmmwb → ogsq(32) → outsz → ogfile_hs → lcdfill → dump`

Each step is its own USB service cycle: Mass Storage → service mode → upload one small program that patches memory and verifies the readback → back to Mass Storage. Every write compares each byte against its expected stock value first and rolls itself back on any mismatch.

## Running it (macOS)

Requirements: Python 3.9+ and `pyusb` (`pip3 install --user pyusb`). An admin password is needed per live run.

**Before you start**

1. Camera menu shows **Ver. 1.02** (MENU → Setup → Setup Option → Version).
2. **USB Connection Mode: Mass Storage** (MENU → Setup → USB).
3. Dial on the **still** position. Set the recording format before applying: for 24p, **XAVC HS 4K 24p**.
4. **Cold boot before an apply:** battery out for 10 s, battery in, switch on. The first step refuses once Movie mode has been entered.

**Apply — 24p, the clean result:**

```
cd tools
sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --hevc-only --exact32
```

**Apply — 50p (records, crop the bottom in post):**

```
sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --hevc-only --path50
```

The check must say **VERDICT READY** before anything is written. When the camera asks to reconnect, unplug and replug the USB cable (do not switch the camera off). The run ends with a read-only dump.

**Put it back:** add `--putback` to the same command, or just cold boot (battery out for 10 s). Either returns the camera to stock.

**Apply — XAVC S-I 4K All-Intra (built, needs a V90 card to test):**

```
sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --si
```

Other flags: `--dry-run` (no writes), `--step <name>` (one step). `--s2448` / `--s2448only` are the long-GOP XAVC S attempts — **they crash**, kept only for the record.

## Safety

- **RAM only. Nothing is flashed.** A cold boot removes every change.
- **On a crash or hang, do not pull the battery first.** Run `--putback`, or let the dump finish, so a crash record is captured; then pull the battery.
- **A crash loses the current clip** (no recovery file). So record → stop → go straight to Mass Storage; do not re-enter Movie mode after a clip.
- Keep the camera switched on from the first step to the last. If USB shows `driver=none`, unplug/replug the cable only (patches stay).

## Credit

Method, helper design and the A6700 open-gate work: **[ArcaneLantern](https://github.com/ArcaneLantern)** and the A6700 kit's contributor. This fork re-derives it for the ZV-E10 II 1.02 and documents what runs. USB transport is the vendored [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) (pinned, unmodified).

Nothing here contains or distributes Sony's firmware or camera dumps. Only measured byte changes and our own programs are published.
