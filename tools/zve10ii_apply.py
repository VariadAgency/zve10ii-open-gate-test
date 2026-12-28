"""ZVE10 II (ILCE-ZVE10M2) firmware 1.02: open-gate apply.

Sends write libraries to the camera one at a time, in the prescribed order.
Each step is a separate USB session.  Between sessions the camera stays
powered on (the user must NOT pull the battery).

  sudo python3 -I zve10ii_apply.py --dry-run
  sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02

Steps (in order):
  1. check    — read-only readcheck (VERDICT READY required)
  2. dmmwb    — DMM write-buffer size
  3. ogsq     — sensor cells + stored records
  4. outsz    — output-size table
  5. ogfile   — av-cam.bin + libmpr.so (encoder/main-processor)
  6. lcdfill  — LCD/screen fill settings
  7. dump     — read-only dump of the modified state

Putback reverses in opposite order: lcdfill → ogfile → outsz → ogsq → dmmwb.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import struct
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Self-contained layout: the USB transport (CT1) and PMCA-RE are bundled under tools/.
CT1_DIR = HERE / "camera_tests" / "CT1_usb_first_contact"
CT6_DIR = HERE / "camera_tests" / "CT6_memory_read_check"
PRIVATE_ROOT = HERE.parent / "camera_private"

_USER_SITE = Path.home() / "Library" / "Python" / ("%d.%d" % sys.version_info[:2]) / "lib" / "python" / "site-packages"
if _USER_SITE.is_dir() and str(_USER_SITE) not in sys.path:
    sys.path.append(str(_USER_SITE))

sys.path.insert(0, str(CT1_DIR))
sys.path.insert(0, str(CT6_DIR))
import ct1_common as c
import ct1_stage2_service as service

FIRMWARE = "1.02"
MODEL = "ILCE-ZVE10M2"
DEVICE_INFO = HERE / "DeviceInfo.xml"

KNOWN_PATH = b"../../usr/share/pmbp/DeviceInfo.xml"
CMDLINE_PATH = b"../../proc/cmdline"
LIB_PATH = b"/tmp/jiritsu/libJit.so"
CHECK_RESULT_PATH = b"../../tmp_wbshd/readcheck_result.txt"
WRITE_RESULT_PATH = b"../../tmp_wbshd/write_result.txt"
BUSY_PATH = b"../../tmp/jbusy"

SET_FILE_PATH = 0x400F
GET_FILE2 = 0x4011
SET_FILE2 = 0x4010
FILE_DELETE2 = 0x4012
ST_OK = 0
ST_NO_FILE = 0x10000006
LIB_MAX = 100000  # write libraries can be up to ~90 KB

STATUS_TEXT = {
    ST_OK: "ok", ST_NO_FILE: "no such file",
    0x10000000: "written, but the camera could not load it",
    0x10000011: "refused: /tmp/jbusy exists",
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def text(status):
    return "no status" if status is None else "0x%08x (%s)" % (status, STATUS_TEXT.get(status, "unknown"))


# ---- Steps: (name, apply_so, putback_so, result_path, description) ----
STEPS_APPLY = [
    ("dmmwb",   "libJit_zve10ii_dmmwb_apply.so",   WRITE_RESULT_PATH, "DMM write-buffer sizes"),
    ("ogsq",    "libJit_zve10ii_ogsq_apply.so",     WRITE_RESULT_PATH, "sensor cells + stored records"),
    ("outsz",   "libJit_zve10ii_outsz_apply.so",    WRITE_RESULT_PATH, "output-size table"),
    ("ogfile",  "libJit_zve10ii_ogfile_apply.so",    WRITE_RESULT_PATH, "av-cam.bin + libmpr.so"),
    ("lcdfill", "libJit_zve10ii_lcdfill_apply.so",   WRITE_RESULT_PATH, "LCD/screen fill"),
]

STEPS_APPLY_HS = [
    ("dmmwb",      "libJit_zve10ii_dmmwb_apply.so",      WRITE_RESULT_PATH, "DMM write-buffer sizes"),
    ("ogsq",       "libJit_zve10ii_ogsq_apply.so",        WRITE_RESULT_PATH, "sensor cells + stored records"),
    ("outsz",      "libJit_zve10ii_outsz_apply.so",       WRITE_RESULT_PATH, "output-size table"),
    ("ogfile_hs",  "libJit_zve10ii_ogfile_hs_apply.so",   WRITE_RESULT_PATH, "av-cam.bin + libmpr.so (HEVC only)"),
    ("lcdfill",    "libJit_zve10ii_lcdfill_apply.so",      WRITE_RESULT_PATH, "LCD/screen fill"),
]

STEPS_PUTBACK = [
    ("lcdfill", "libJit_zve10ii_lcdfill_putback.so", WRITE_RESULT_PATH, "LCD/screen fill putback"),
    ("ogfile",  "libJit_zve10ii_ogfile_putback.so",  WRITE_RESULT_PATH, "av-cam.bin + libmpr.so putback"),
    ("outsz",   "libJit_zve10ii_outsz_putback.so",   WRITE_RESULT_PATH, "output-size table putback"),
    ("ogsq",    "libJit_zve10ii_ogsq_putback.so",    WRITE_RESULT_PATH, "sensor cells putback"),
    ("dmmwb",   "libJit_zve10ii_dmmwb_putback.so",   WRITE_RESULT_PATH, "DMM write-buffer putback"),
]

STEPS_PUTBACK_HS = [
    ("lcdfill",    "libJit_zve10ii_lcdfill_putback.so",    WRITE_RESULT_PATH, "LCD/screen fill putback"),
    ("ogfile_hs",  "libJit_zve10ii_ogfile_hs_putback.so",  WRITE_RESULT_PATH, "av-cam.bin + libmpr.so putback (HEVC only)"),
    ("outsz",      "libJit_zve10ii_outsz_putback.so",      WRITE_RESULT_PATH, "output-size table putback"),
    ("ogsq",       "libJit_zve10ii_ogsq_putback.so",       WRITE_RESULT_PATH, "sensor cells putback"),
    ("dmmwb",      "libJit_zve10ii_dmmwb_putback.so",      WRITE_RESULT_PATH, "DMM write-buffer putback"),
]

CHECK_SO = HERE / "libJit_zve10ii_check_v3.so"
CHECK_SHA = "dec11f06fbeb51e3f0f05d3670bf2bbe9e1a1061b6a4093c9294eadad7a8ec86"
DUMP_SO = HERE / "libJit_zve10ii_dump.so"


def load_library(path):
    p = HERE / path if not Path(path).is_absolute() else Path(path)
    data = p.read_bytes()
    if len(data) == 0 or len(data) > LIB_MAX:
        raise SystemExit("library %s has wrong size (%d bytes)" % (p.name, len(data)))
    return data, sha256(data)


class WriteGuard(c.ServiceGuard):
    def __init__(self, device, session, rule_list, lib, result_path):
        super().__init__(device, session, rule_list)
        self._big = len(lib) + 7
        self._result_path = result_path
        self.writes = 0

    def _send(self, pFunc, data, _oData):
        if len(data) > 0x1000 and len(data) != self._big:
            raise c.GuardRefusal("a %d-byte service packet that is not the pinned library" % len(data))
        device = self._device
        header = struct.pack(c.SENSER_HEADER, len(data), pFunc, device._sequence, 0, 0, 0, 0)
        device.driver.write(header + bytes(data))
        response, out = c.read_service_answer(device.driver, device._sequence, self.session.log)
        device._sequence += 1
        return response, out

    def send(self, pFunc, data, oData=None):
        name = c.classify_service_packet(pFunc, data, self.rules)
        if name == "SET_FILE2" and self._path_set != LIB_PATH:
            raise c.GuardRefusal("SET_FILE2 when path is not %s" % LIB_PATH.decode())
        if name == "FILE_DELETE2" and self._path_set not in (LIB_PATH, self._result_path):
            raise c.GuardRefusal("FILE_DELETE2 for unexpected path")
        if name == "SET_FILE2":
            if self.writes:
                raise c.GuardRefusal("second file write")
            self.writes += 1
        return super().send(pFunc, data, oData)


def make_rules(lib, lib_sha, result_path):
    all_paths = (KNOWN_PATH, CMDLINE_PATH, LIB_PATH, CHECK_RESULT_PATH, WRITE_RESULT_PATH, BUSY_PATH)
    return {
        (c.PFUNC_ADJUST, 0x1001, SET_FILE_PATH): ("SET_FILE_PATH", lambda p: p[:1] == b"\x00" and p[1:] in all_paths),
        (c.PFUNC_ADJUST, 0x1001, GET_FILE2): ("GET_FILE2", lambda p: p == b"\x00\xff\x00"),
        (c.PFUNC_ADJUST, 0x1001, SET_FILE2): ("SET_FILE2", lambda p: p == b"\x00\xff\x00" + lib and sha256(p[3:]) == lib_sha),
        (c.PFUNC_ADJUST, 0x1001, FILE_DELETE2): ("FILE_DELETE2", lambda p: p == b"\x00\xff"),
    }


def command(camera, code, payload):
    answer = camera._sendAdjustControlPacket(0x1001, code, payload)
    if len(answer) < 4:
        return None, b""
    return struct.unpack_from("<I", answer)[0], answer[4:]


def select(camera, path):
    status, _ = command(camera, SET_FILE_PATH, b"\x00" + path)
    if status not in (None, ST_OK):
        raise c.StopTest("selecting %s: status %s" % (path.decode(), text(status)))


def read_file(camera, path):
    select(camera, path)
    status, data = command(camera, GET_FILE2, b"\x00\xff\x00")
    if status == ST_OK:
        return True, data
    if status == ST_NO_FILE:
        return False, b""
    raise c.StopTest("reading %s: status %s" % (path.decode(), text(status)))


def remove_lib(session, camera, out):
    out["remove_status"] = out["library_on_camera_after"] = None
    try:
        select(camera, LIB_PATH)
        out["remove_status"], _ = command(camera, FILE_DELETE2, b"\x00\xff")
        session.say("  remove library: %s" % text(out["remove_status"]))
    except Exception as exc:
        out["remove_error"] = str(exc)
        session.say("  remove failed: %s" % exc)
    try:
        there, data = read_file(camera, LIB_PATH)
        out["library_on_camera_after"] = there and len(data) > 0
    except Exception:
        pass
    if out["library_on_camera_after"] is False:
        session.say("  library removed OK")
    else:
        session.say("  !! LIBRARY MAY STILL BE ON CAMERA")


def run_step(session, inner, step_name, lib_data, lib_sha, result_path, description):
    """Run a single write step as one USB session."""
    from pmca.usb.sony import SonySenserAuthDevice, SonySenserCamera, SonySenserDevice

    out = {"step": step_name, "description": description, "library_sha256": lib_sha, "library_sent": False}

    driver = c.GuardedDriver(inner, session, "senser")
    auth = SonySenserAuthDevice(driver)
    session.say("  authenticating")
    auth.start()
    try:
        auth.authenticate()
        device = SonySenserDevice(driver)
        rules = make_rules(lib_data, lib_sha, result_path)
        WriteGuard(device, session, rules, lib_data, result_path)
        camera = SonySenserCamera(device)

        # known-answer check
        want = DEVICE_INFO.read_bytes()
        there, data = read_file(camera, KNOWN_PATH)
        if not there or data != want:
            raise c.StopTest("DeviceInfo.xml mismatch — wrong camera or firmware?")

        # check no library present
        there, data = read_file(camera, LIB_PATH)
        if there and len(data) > 0:
            raise c.StopTest("libJit.so already on camera (%d bytes). Cold boot first." % len(data))

        # check not busy
        there, data = read_file(camera, BUSY_PATH)
        if there and len(data) > 0:
            raise c.StopTest("/tmp/jbusy exists. Camera refuses to load.")

        # delete old result if present
        there, old = read_file(camera, result_path)
        if there and len(old) > 0:
            session.say("  removing old result (%d bytes)" % len(old))
            select(camera, result_path)
            command(camera, FILE_DELETE2, b"\x00\xff")

        # send the library
        select(camera, LIB_PATH)
        session.say("  sending library (%d bytes, %s)" % (len(lib_data), lib_sha[:16]))
        out["library_sent"] = True
        status, _ = command(camera, SET_FILE2, b"\x00\xff\x00" + lib_data)
        out["write_status"] = status
        session.say("  write+load: %s" % text(status))

        # remove library
        remove_lib(session, camera, out)

        # fetch result
        there, result = read_file(camera, result_path)
        if not there or len(result) == 0:
            raise c.StopTest("no result file — helper did not run?")
        out["result_bytes"] = len(result)
        out["result_sha256"] = sha256(result)

        result_ok = b"RESULT OK" in result
        result_failed = b"RESULT FAILED" in result
        out["result_ok"] = result_ok
        out["result_failed"] = result_failed

        session.say("  result: %d bytes, %s" % (len(result), "OK" if result_ok else "FAILED" if result_failed else "UNKNOWN"))

    finally:
        auth.stop()
        session.say("  stop request sent")

    return out, result


class Session:
    def __init__(self, session_dir):
        self.t0 = time.monotonic()
        self.events = []
        self.files = {}
        self.results = {"model": MODEL, "firmware": FIRMWARE,
                        "pc": {"platform": platform.platform(), "python": sys.version.split()[0]}}
        self.dir = session_dir

    def log(self, kind, **fields):
        event = {"t": round(time.monotonic() - self.t0, 4), "kind": kind}
        event.update(fields)
        self.events.append(event)
        return event

    def say(self, msg):
        self.log("note", text=msg)
        print(msg, flush=True)

    def save_bytes(self, name, data):
        digest = sha256(data)
        self.files[name] = {"bytes": len(data), "sha256": digest}
        with (self.dir / name).open("xb") as out:
            out.write(data)
        self.log("file_saved", name=name, bytes=len(data), sha256=digest)
        return digest

    def finish(self, status, error=None):
        manifest = {"model": MODEL, "firmware": FIRMWARE, "status": status, "error": error,
                    "files": self.files, "results": self.results}
        (self.dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        with (self.dir / "transcript.jsonl").open("w", encoding="utf-8") as out:
            for event in self.events:
                out.write(json.dumps(event) + "\n")
        print("Session folder: %s" % self.dir, flush=True)
        print("Status: %s%s" % (status, (" (%s)" % error) if error else ""), flush=True)


def reconnect(session, timeout=60):
    """Wait for the camera to come back after a USB disconnect."""
    session.say("Waiting for camera to reconnect (%d s timeout)..." % timeout)
    session.say("  (waiting 8 s for USB to settle)")
    time.sleep(8)
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            inner = service.connect(session)
            session.say("Camera reconnected")
            return inner
        except Exception:
            time.sleep(4)
    raise c.StopTest("camera did not reconnect within %d seconds" % timeout)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--firmware-shown", help="must be 1.02")
    ap.add_argument("--putback", action="store_true", help="reverse: undo all write steps")
    ap.add_argument("--hevc-only", action="store_true", help="use HEVC-only ogfile (no AVC patches)")
    ap.add_argument("--step", help="run only this step (e.g. outsz, ogfile_hs)")
    ap.add_argument("--skip-check", action="store_true", help="skip the initial readcheck (not recommended)")
    ap.add_argument("--exact32", action="store_true", help="use exact 3:2 sensor window ogsq32 (5952x3968) instead of ogsq")
    ap.add_argument("--path50", action="store_true", help="50/60p test path: ogsq50 sensor + ogfile_hs50 encoder (24/25/50p HEVC)")
    ap.add_argument("--s2448", action="store_true", help="XAVC S path: ogsq32 window + ogfile_s2448 (HEVC 2560 + AVC/XAVC S 2448, level-conformant)")
    ap.add_argument("--s2448only", action="store_true", help="XAVC S consistent path: everything at 3840x2448 (outsz2448 + ogfile_2448u, HEVC also 2448)")
    ap.add_argument("--si", action="store_true", help="XAVC S-I (All-Intra) path: ogsq32 window + ogfilesi (full 3840x2560, ported from a6700 verified S-I design)")
    args = ap.parse_args()

    if args.hevc_only:
        steps = STEPS_PUTBACK_HS if args.putback else STEPS_APPLY_HS
    else:
        steps = STEPS_PUTBACK if args.putback else STEPS_APPLY
    if args.exact32:
        so_a = "libJit_zve10ii_ogsq32_apply.so"
        so_p = "libJit_zve10ii_ogsq32_putback.so"
        desc = "sensor cells + records (exact 3:2 window 5952x3968)"
        swapped = []
        for st in steps:
            if st[0] == "ogsq":
                so = so_p if args.putback else so_a
                swapped.append(("ogsq32", so, st[2], desc + (" putback" if args.putback else "")))
            else:
                swapped.append(st)
        steps = swapped
    if args.path50:
        pb = "_putback" if args.putback else "_apply"
        swap = {
            "ogsq":      ("ogsq50",      "libJit_zve10ii_ogsq50%s.so" % pb,      "sensor cells + records 50p (mode 0x820)"),
            "ogfile_hs": ("ogfile_hs50", "libJit_zve10ii_ogfile_hs50%s.so" % pb, "av-cam.bin + libmpr.so (HEVC 24/25/50p; 12 of 15 50p profiles included (3 flagged))"),
        }
        steps = [((swap[st[0]][0], swap[st[0]][1], st[2], swap[st[0]][2]) if st[0] in swap else st) for st in steps]
    if args.s2448:
        pb = "_putback" if args.putback else "_apply"
        swap = {
            "ogsq":      ("ogsq32",       "libJit_zve10ii_ogsq32%s.so" % pb,       "sensor cells + records (exact 3:2 window 5952x3968)"),
            "ogfile_hs": ("ogfile_s2448", "libJit_zve10ii_ogfile_s2448%s.so" % pb, "av-cam.bin + libmpr.so (HEVC 2560 + AVC/XAVC S 2448, 24/25p)"),
        }
        steps = [((swap[st[0]][0], swap[st[0]][1], st[2], swap[st[0]][2]) if st[0] in swap else st) for st in steps]
    if args.s2448only:
        pb = "_putback" if args.putback else "_apply"
        swap = {
            "ogsq":      ("ogsq32",       "libJit_zve10ii_ogsq32%s.so" % pb,       "sensor cells + records (exact 3:2 window 5952x3968)"),
            "outsz":     ("outsz2448",    "libJit_zve10ii_outsz2448%s.so" % pb,    "output-size table -> 3840x2448 (consistent)"),
            "ogfile_hs": ("ogfile_2448u", "libJit_zve10ii_ogfile_2448u%s.so" % pb, "av-cam.bin + libmpr.so (ALL codecs @ 3840x2448, consistent)"),
        }
        steps = [((swap[st[0]][0], swap[st[0]][1], st[2], swap[st[0]][2]) if st[0] in swap else st) for st in steps]
    if args.si:
        pb = "_putback" if args.putback else "_apply"
        swap = {
            "ogsq":      ("ogsq32",    "libJit_zve10ii_ogsq32%s.so" % pb,    "sensor cells + records (exact 3:2 window 5952x3968)"),
            "ogfile_hs": ("ogfilesi",  "libJit_zve10ii_ogfilesi%s.so" % pb,  "av-cam.bin + libmpr.so (XAVC S-I 4K 3840x2560, 24/25p All-Intra)"),
        }
        steps = [((swap[st[0]][0], swap[st[0]][1], st[2], swap[st[0]][2]) if st[0] in swap else st) for st in steps]
    # Allow --step ogfile_hs without requiring --hevc-only
    ALL_KNOWN_STEPS = {
        "ogfile_hs":         ("ogfile_hs", "libJit_zve10ii_ogfile_hs_apply.so",   WRITE_RESULT_PATH, "av-cam.bin + libmpr.so (HEVC only)"),
        "ogfile_hs_putback": ("ogfile_hs", "libJit_zve10ii_ogfile_hs_putback.so", WRITE_RESULT_PATH, "av-cam.bin + libmpr.so putback (HEVC only)"),
        "ogsq32":            ("ogsq32", "libJit_zve10ii_ogsq32_apply.so",         WRITE_RESULT_PATH, "sensor cells + records (exact 3:2 window 5952x3968)"),
        "ogsq32_putback":    ("ogsq32", "libJit_zve10ii_ogsq32_putback.so",       WRITE_RESULT_PATH, "sensor cells + records putback (exact 3:2 window)"),
        "ogsq50":            ("ogsq50", "libJit_zve10ii_ogsq50_apply.so",         WRITE_RESULT_PATH, "sensor cells + records 50p (mode 0x820)"),
        "ogsq50_putback":    ("ogsq50", "libJit_zve10ii_ogsq50_putback.so",       WRITE_RESULT_PATH, "sensor cells + records 50p putback"),
        "ogfile_hs50":       ("ogfile_hs50", "libJit_zve10ii_ogfile_hs50_apply.so",   WRITE_RESULT_PATH, "av-cam.bin + libmpr.so (HEVC 24/25/50p; 12 of 15 50p profiles included (3 flagged))"),
        "ogfile_hs50_putback": ("ogfile_hs50", "libJit_zve10ii_ogfile_hs50_putback.so", WRITE_RESULT_PATH, "av-cam.bin + libmpr.so putback (HEVC 24/25/50p)"),
        "ogfile_s2448":        ("ogfile_s2448", "libJit_zve10ii_ogfile_s2448_apply.so",   WRITE_RESULT_PATH, "av-cam.bin + libmpr.so (HEVC 2560 + AVC/XAVC S 2448)"),
        "ogfile_s2448_putback": ("ogfile_s2448", "libJit_zve10ii_ogfile_s2448_putback.so", WRITE_RESULT_PATH, "av-cam.bin + libmpr.so putback (HEVC 2560 + AVC 2448)"),
        "ogfilesi":            ("ogfilesi", "libJit_zve10ii_ogfilesi_apply.so",   WRITE_RESULT_PATH, "XAVC S-I 4K 3840x2560 (All-Intra, ported from a6700)"),
        "ogfilesi_putback":    ("ogfilesi", "libJit_zve10ii_ogfilesi_putback.so", WRITE_RESULT_PATH, "XAVC S-I 4K putback"),
    }
    if args.step:
        steps = [s for s in steps if s[0] == args.step]
        if not steps and args.step in ALL_KNOWN_STEPS:
            key = args.step + ("_putback" if args.putback else "")
            if key in ALL_KNOWN_STEPS:
                steps = [ALL_KNOWN_STEPS[key]]
            else:
                steps = [ALL_KNOWN_STEPS[args.step]]
        if not steps:
            raise SystemExit("unknown step %r" % args.step)

    if args.dry_run:
        print("DRY RUN — nothing is sent.\n")
        if not args.putback and not args.skip_check:
            print("Step 0: read-only readcheck (VERDICT READY required)")
        for i, (name, so, rp, desc) in enumerate(steps, 1):
            lib_path = HERE / so
            exists = lib_path.is_file()
            if exists:
                data = lib_path.read_bytes()
                print("Step %d: %s — %s (%s, %d bytes, SHA-256 %s)" % (i, name, desc, so, len(data), sha256(data)[:16]))
            else:
                print("Step %d: %s — %s (%s) !! MISSING" % (i, name, desc, so))
        if not args.putback:
            print("Step %d: read-only dump" % (len(steps) + 1))
        return

    if not args.go or args.firmware_shown != FIRMWARE:
        raise SystemExit("needs --go --firmware-shown %s" % FIRMWARE)
    if sys.platform != "win32" and os.geteuid() != 0:
        raise SystemExit("needs root (sudo). Nothing sent.")

    c.EXPECTED_FIRMWARE = FIRMWARE
    PRIVATE_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mode = "putback" if args.putback else "apply"
    session_dir = PRIVATE_ROOT / ("ZVE10II_%s_%s" % (stamp, mode))
    session_dir.mkdir(parents=True, exist_ok=False)
    session = Session(session_dir)

    all_results = []
    try:
        # Step 0: read-only check (unless skipped or putback)
        if not args.putback and not args.skip_check:
            session.say("=== Step 0: read-only readcheck ===")
            check_data, check_sha = load_library(str(CHECK_SO))
            if check_sha != CHECK_SHA:
                raise c.StopTest("check library SHA-256 mismatch")
            inner = service.connect(session)
            try:
                out, result = run_step(session, inner, "check", check_data, check_sha,
                                       CHECK_RESULT_PATH, "read-only readcheck")
                session.save_bytes("check_result.txt", result)
                if b"VERDICT READY" not in result:
                    raise c.StopTest("VERDICT NOT READY — refusing to write. See check_result.txt")
                session.say("VERDICT READY — proceeding with write steps")
                all_results.append(out)
            finally:
                time.sleep(3)
                c.print_pnp(session, "after check")

        # Write steps
        need_reconnect = not args.skip_check  # first step after check uses reconnect; with --skip-check use direct connect
        for i, (name, so, result_path, desc) in enumerate(steps, 1):
            session.say("\n=== Step %d: %s — %s ===" % (i, name, desc))
            lib_data, lib_sha = load_library(str(HERE / so))
            session.say("Library: %s, %d bytes, SHA-256 %s" % (so, len(lib_data), lib_sha[:16]))

            if need_reconnect:
                inner = reconnect(session)
            else:
                session.say("Direct connect (first step, no prior service cycle)")
                inner = service.connect(session)
                need_reconnect = True
            try:
                out, result = run_step(session, inner, name, lib_data, lib_sha, result_path, desc)
                fname = "%s_%s_result.txt" % (name, mode)
                session.save_bytes(fname, result)
                all_results.append(out)

                if not out.get("result_ok"):
                    session.say("!! Step %s FAILED — stopping. Camera may be in a partial state." % name)
                    session.say("!! Remaining steps were NOT applied.")
                    if not args.putback:
                        session.say("!! To revert: sudo python3 -I zve10ii_apply.py --go --firmware-shown 1.02 --putback")
                    break
                session.say("Step %s: OK" % name)
            finally:
                time.sleep(3)
                c.print_pnp(session, "after %s" % name)

        # Final dump (apply only, all steps OK)
        if not args.putback and all(r.get("result_ok") for r in all_results if r.get("step") != "check"):
            if DUMP_SO.is_file():
                session.say("\n=== Final step: read-only dump ===")
                dump_data, dump_sha = load_library(str(DUMP_SO))
                inner = reconnect(session, timeout=30)
                try:
                    out, result = run_step(session, inner, "dump", dump_data, dump_sha,
                                           CHECK_RESULT_PATH, "read-only dump after apply")
                    session.save_bytes("dump_result.txt", result)
                    all_results.append(out)
                finally:
                    time.sleep(3)
                    c.print_pnp(session, "after dump")
            else:
                session.say("Dump library not found (%s), skipping dump step" % DUMP_SO.name)

        session.results["steps"] = all_results
        session.finish("completed")

    except c.StopTest as exc:
        session.results["steps"] = all_results
        session.finish("stopped", str(exc))
    except Exception as exc:
        session.results["steps"] = all_results
        session.finish("failed", "%s: %s" % (type(exc).__name__, exc))
        raise
    finally:
        uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
        if uid and gid:
            for p in session_dir.rglob("*"):
                os.chown(p, int(uid), int(gid))
            os.chown(session_dir, int(uid), int(gid))

    print("\n=== Summary ===")
    for r in all_results:
        status = "OK" if r.get("result_ok") else "FAILED" if r.get("result_failed") else "?"
        print("  %s: %s" % (r["step"], status))


if __name__ == "__main__":
    main()
