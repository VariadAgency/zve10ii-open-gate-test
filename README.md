# ZV-E10 II open gate: test kit (firmware 1.02)

<p><b>Work in progress (2026-11-28). A port of the ArcaneLantern A6700 open-gate kit to the Sony ZV-E10 II (ILCE-ZVE10M2) firmware 1.02.</b> This is an independent fork: it carries the A6700 kit's method — a read-only check before any write, one USB service session per step, patches only to the running camera's memory — re-derived against the ZV-E10 II's own 1.02 firmware. Nothing is flashed. A cold boot (battery out for 10 seconds) removes every change.</p>

**Status: open gate records on this camera, in one format, confirmed on hardware.**

- **XAVC HS 4K at 23.98p / 25p → open gate confirmed.** 3840 × 2560 (3:2), 3:2 on the rear screen, on a real ZV-E10 II running 1.02.
- **XAVC S 4K crashes.** 3840 × 2560 is 38,400 macroblocks per frame; H.264 Level 5.1 allows 36,864. The camera's AVC encoder bails and the camera restarts. **Use HEVC (XAVC HS), not XAVC S.**
- **50p crashes.** The current patch set covers only 23.98p and 25p. The output pipeline is moved to 2560 globally, but the 50p descriptors stay at 2160 → mismatch → red screen → restart after ~0.5 s. **Set the camera to 24p (or 25p on PAL) before applying.** Extending the design to 50p is an open item.

No open-gate sample clip has been captured and analysed yet — the first good HS 24p run was confirmed on screen only.

This kit has been run on **macOS (Apple Silicon)** only. There are no Windows or Android launchers yet.

---

## What this kit is

The ZV-E10 II shares the A6700's 26 MP BSI APS-C sensor and BIONZ XR processor. Open gate reads the full sensor height and records 3:2 (3840 × 2560) instead of the 16:9 crop (3840 × 2160). Two things that usually block a port are settled here:

- **Service route — identical to the A6700.** `DeviceInfo.xml` is byte-for-byte the A6700's, so the USB service login is unchanged. The read-only check confirms the camera as `ILCE-ZVE10M2` / `1.02` and reads every patch site before any write.
- **Raw write buffer — identical to the A6700.** In `DmmCfg.bin` the stock unit (20,189,696 bytes) and both parents map over 1:1, with the same headroom. The open-gate size (23,943,680) fits. So the ZV-E1 small-buffer crash does not apply here.

Everything else — sensor records, output-size table, encoder descriptors, MP4 header height, rear-screen fit — was re-derived against 1.02. Details and the address table are in [`PORT_NOTES.md`](PORT_NOTES.md).

## The apply sequence

`check (VERDICT READY) → dmmwb → ogsq → outsz → ogfile → lcdfill → dump`

Each step is its own USB service cycle: the camera appears as Mass Storage, the script switches it to service mode, uploads one small program that patches memory and verifies the readback, then the camera returns to Mass Storage. Every write compares each byte against its expected stock value first and rolls itself back on any mismatch.

| Step | What it changes | writes to camera? |
|---|---|---|
| check | reads coprocessor RAM, confirms the 1.02 firmware (hashes + code pages). Verdict READY / NOT READY | No |
| dmmwb | DMM write-buffer sizes for 3840 × 2560 | Yes: memory only |
| ogsq | sensor cells + stored mode records | Yes: memory only |
| outsz | output-size table: 4K class 2160 → 2560 | Yes: memory only |
| ogfile | av-cam.bin descriptors/profiles + libmpr.so (MP4 height, comb rows) | Yes: memory only |
| lcdfill | rear screen fill for 3:2 | Yes: memory only |
| dump | reads the relevant RAM range for diagnosis | No |

`ogfile` has two variants: the full one patches both HEVC and AVC, the **HEVC-only** one (`--hevc-only`) patches HEVC alone. Because XAVC S crashes, **HEVC-only is the recommended path** until the AVC level limit is solved.

## Running it (macOS)

Requirements: Python 3.9+ and `pyusb` (`pip3 install --user pyusb`). An admin password is needed per live run — macOS keeps its own driver on the camera's USB connection, and only an administrator can hand the camera to the script.

**Before you start**

1. Camera menu shows **Ver. 1.02** (MENU → Setup → Setup Option → Version). On any other version, stop.
2. **USB Connection Mode: Mass Storage** (MENU → Setup → USB).
3. Dial on the **still** position, set the recording format to **XAVC HS 4K, 24p** (25p on PAL).
4. **Cold boot before an apply:** battery out for 10 s, battery in, switch on. The first step changes the memory manager and refuses once Movie mode has been entered.

**Apply (HEVC, the confirmed path):**

```
cd tools
sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --hevc-only
```

The check must say **VERDICT READY** before anything is written. When the camera asks to reconnect, unplug and replug the USB cable (do not switch the camera off). The run ends with a read-only dump.

**Put it back:**

```
sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --hevc-only --putback
```

Or just cold boot: battery out for 10 s. Either returns the camera to stock.

Useful flags: `--dry-run` (no writes), `--step <name>` (run one step, e.g. `--step outsz`), `--hevc-only` (HEVC descriptors only — leave AVC at stock).

## Safety

- **RAM only. Nothing is flashed.** Each step writes one program file to the camera's RAM disk, which the camera loads once; the step deletes it in the same session. A cold boot removes every change.
- **On a crash or hang, do not pull the battery first.** Run `--putback`, or let the dump finish, so a crash record is captured; then pull the battery.
- **Keep the camera switched on** from the first step to the last.
- If USB shows `driver=none` after a cycle, unplug and replug the cable only — the RAM patches stay. A full cold boot is battery out for 10–30 s.

## Credit

Method, helper design and the A6700 open-gate work: **[ArcaneLantern](https://github.com/ArcaneLantern)** and the A6700 kit's contributor. This fork only re-derives it for the ZV-E10 II 1.02 and documents what runs. USB transport is ArcaneLantern's vendored [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) (pinned, unmodified).

Nothing here contains or distributes Sony's firmware. Only measured byte changes and our own programs are published.
