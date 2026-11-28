"""ZVE10 II (ILCE-ZVE10M2) firmware 1.02: read-only check.

Sends the pinned check library to the camera's service partition, the camera
loads it once (constructor runs zve10iiread.c), then deletes it and fetches
the result from the RAM disk.  READ-ONLY: nothing on the camera is changed
except the temporary library file and its result on the RAM disk (gone at
power off).

macOS keeps its own mass-storage driver on the camera; taking it over needs
root.  The launchers ask for the password.

  sudo python3 -I zve10ii_run.py --dry-run
  sudo python3 -I zve10ii_run.py --go --firmware-shown 1.02

The camera must be connected via USB with USB Connection Mode = Mass Storage
(Bildübertragung MSC) and the mode dial on STILL (Foto).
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
PMCA_DIR = HERE / "third_party" / "sony-pmca-re"

# sudo python3 -I drops user site-packages; pyusb lives there on this Mac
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
PRIVATE_ROOT = HERE.parent / "camera_private"
CHECK_SO = HERE / "libJit_zve10ii_check_v3.so"
CHECK_SHA = "dec11f06fbeb51e3f0f05d3670bf2bbe9e1a1061b6a4093c9294eadad7a8ec86"

KNOWN_PATH = b"../../usr/share/pmbp/DeviceInfo.xml"
CMDLINE_PATH = b"../../proc/cmdline"
LIB_PATH = b"/tmp/jiritsu/libJit.so"
RESULT_PATH = b"../../tmp_wbshd/readcheck_result.txt"
BUSY_PATH = b"../../tmp/jbusy"
PATHS = (KNOWN_PATH, CMDLINE_PATH, LIB_PATH, RESULT_PATH, BUSY_PATH)

SET_FILE_PATH = 0x400F
GET_FILE2 = 0x4011
SET_FILE2 = 0x4010
FILE_DELETE2 = 0x4012
ST_OK = 0
ST_NO_FILE = 0x10000006
LIB_MAX = 65520

STATUS_TEXT = {
    ST_OK: "ok", ST_NO_FILE: "no such file",
    0x10000000: "written, but the camera could not load it",
    0x10000011: "refused: /tmp/jbusy exists",
    0x1000000B: "remove failed",
    0x1000000F: "refused: service partition full",
    0x10000004: "service partition did not mount",
    0x10000008: "open for writing failed",
    0x10000009: "short write",
    0x10000015: "no transfer buffer",
    0x1000001C: "folder create failed",
    0x10000201: "request refused as malformed",
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def text(status):
    return "no status" if status is None else "0x%08x (%s)" % (status, STATUS_TEXT.get(status, "unknown"))


def library():
    data = CHECK_SO.read_bytes()
    if sha256(data) != CHECK_SHA or not 0 < len(data) <= LIB_MAX:
        raise SystemExit("check .so is not the pinned build (SHA-256 %s, %d bytes). Nothing was sent." % (sha256(data), len(data)))
    return data


def rules(lib):
    return {
        (c.PFUNC_ADJUST, 0x1001, SET_FILE_PATH): ("SET_FILE_PATH", lambda p: p[:1] == b"\x00" and p[1:] in PATHS),
        (c.PFUNC_ADJUST, 0x1001, GET_FILE2): ("GET_FILE2", lambda p: p == b"\x00\xff\x00"),
        (c.PFUNC_ADJUST, 0x1001, SET_FILE2): ("SET_FILE2", lambda p: p == b"\x00\xff\x00" + lib and sha256(p[3:]) == CHECK_SHA),
        (c.PFUNC_ADJUST, 0x1001, FILE_DELETE2): ("FILE_DELETE2", lambda p: p == b"\x00\xff"),
    }


class Guard(c.ServiceGuard):
    def __init__(self, device, session, rule_list, lib):
        super().__init__(device, session, rule_list)
        self._big = len(lib) + 7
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
            raise c.GuardRefusal("SET_FILE2 when the path selected is not %s" % LIB_PATH.decode())
        if name == "FILE_DELETE2" and self._path_set not in (LIB_PATH, RESULT_PATH):
            raise c.GuardRefusal("FILE_DELETE2 when the path selected is not %s or %s" % (LIB_PATH.decode(), RESULT_PATH.decode()))
        if name == "SET_FILE2":
            if self.writes:
                raise c.GuardRefusal("a second file write in one session")
            self.writes += 1
        return super().send(pFunc, data, oData)


def service_session(session, inner, body, lib):
    from pmca.usb.sony import SonySenserAuthDevice, SonySenserCamera, SonySenserDevice
    driver = c.GuardedDriver(inner, session, "senser")
    session.results["service_usb_id"] = "%04x:%04x" % driver.getId()
    auth = SonySenserAuthDevice(driver)
    session.say("Authenticating")
    auth.start()
    try:
        auth.authenticate()
        device = SonySenserDevice(driver)
        Guard(device, session, rules(lib), lib)
        body(SonySenserCamera(device))
    finally:
        auth.stop()
        session.say("Stop request sent")


def command(camera, code, payload):
    answer = camera._sendAdjustControlPacket(0x1001, code, payload)
    if len(answer) < 4:
        return None, b""
    return struct.unpack_from("<I", answer)[0], answer[4:]


def select(camera, path):
    status, _ = command(camera, SET_FILE_PATH, b"\x00" + path)
    if status not in (None, ST_OK):
        raise c.StopTest("selecting %s: status %s" % (path.decode(), text(status)))


def read(camera, path):
    select(camera, path)
    status, data = command(camera, GET_FILE2, b"\x00\xff\x00")
    if status == ST_OK:
        return True, data
    if status == ST_NO_FILE:
        return False, b""
    raise c.StopTest("reading %s: status %s" % (path.decode(), text(status)))


def known_answer(session, camera):
    want = DEVICE_INFO.read_bytes()
    there, data = read(camera, KNOWN_PATH)
    if not there or data != want:
        raise c.StopTest("DeviceInfo.xml does not match the 1.02 file (%s); nothing else is sent"
                         % ("no file" if not there else "%d bytes, SHA-256 %s" % (len(data), sha256(data)[:16])))
    session.say("Known-answer read: DeviceInfo.xml equals the 1.02 file")


def remove(session, camera, out):
    out["remove_status"] = out["library_on_camera_after"] = None
    try:
        select(camera, LIB_PATH)
        out["remove_status"], _ = command(camera, FILE_DELETE2, b"\x00\xff")
        session.say("Remove request: status %s" % text(out["remove_status"]))
    except c.GuardRefusal:
        raise
    except Exception as exc:
        out["remove_error"] = "%s: %s" % (type(exc).__name__, exc)
        session.say("Remove request got no answer (%s)" % out["remove_error"])
    try:
        confirm_there, confirm_data = read(camera, LIB_PATH)
        out["library_on_camera_after"] = confirm_there and len(confirm_data) > 0
    except c.GuardRefusal:
        raise
    except Exception as exc:
        out["confirm_error"] = "%s: %s" % (type(exc).__name__, exc)
    if out["library_on_camera_after"] is False:
        session.say("Confirmed: /tmp/jiritsu/libJit.so is not on the camera")
    elif out["library_on_camera_after"] is None:
        session.say("!! Could not confirm library removal. Cold boot the camera.")
    else:
        session.say("!! THE LIBRARY MAY STILL BE ON THE SERVICE PARTITION. Cold boot the camera.")


def body_run(session, camera, lib):
    out = session.results["zve10ii"] = {"library_bytes": len(lib), "library_sha256": CHECK_SHA, "library_sent": False}
    known_answer(session, camera)

    # read /proc/cmdline for AVCAM_RESERVE and AVCAM_PHYS discovery
    session.say("Reading /proc/cmdline")
    there, cmdline = read(camera, CMDLINE_PATH)
    if there:
        session.save_bytes("proc_cmdline.txt", cmdline)
        session.say("  /proc/cmdline: %d bytes saved" % len(cmdline))
    else:
        session.say("  /proc/cmdline: not available")

    there, data = read(camera, LIB_PATH)
    if there and len(data) > 0:
        raise c.StopTest("a libJit.so is already on the service partition (%d bytes, SHA-256 %s). "
                         "Nothing was written. Cold boot the camera first." % (len(data), sha256(data)[:16]))
    if there and len(data) == 0:
        session.say("  libJit.so: ST_OK but 0 bytes (ZVE10 II returns OK for absent files)")
    there, _old = read(camera, RESULT_PATH)
    if there and len(_old) > 0:
        session.say("  old result exists (%d bytes) — removing it so the helper can write a fresh one" % len(_old))
        select(camera, RESULT_PATH)
        del_st, _ = command(camera, FILE_DELETE2, b"\x00\xff")
        session.say("  delete old result: status %s" % text(del_st))
        there2, _old2 = read(camera, RESULT_PATH)
        if there2 and len(_old2) > 0:
            raise c.StopTest("could not delete old result (%d bytes still there)" % len(_old2))
        session.say("  old result removed")
    if there and len(_old) == 0:
        session.say("  result: ST_OK but 0 bytes (treating as absent)")
    busy_there, busy_data = read(camera, BUSY_PATH)
    if busy_there and len(busy_data) > 0:
        raise c.StopTest("/tmp/jbusy exists (%d bytes); the camera would refuse the library. Nothing was written." % len(busy_data))
    session.say("Checks passed: no library, no result, not busy")

    select(camera, LIB_PATH)
    session.say("Sending the library (%d bytes)" % len(lib))
    out["library_sent"] = True
    status = None
    try:
        status, _ = command(camera, SET_FILE2, b"\x00\xff\x00" + lib)
    except c.GuardRefusal:
        out["library_sent"] = False
        raise
    except Exception as exc:
        out["write_error"] = "%s: %s" % (type(exc).__name__, exc)
        session.say("The write got no answer (%s)" % out["write_error"])
    out["write_status"] = status
    if "write_error" not in out:
        session.say("Write and load: status %s" % text(status))

    remove(session, camera, out)
    if "write_error" in out:
        raise c.StopTest("the write got no answer; the result is not read")

    there, result = read(camera, RESULT_PATH)
    out["result_found"] = there
    if not there:
        raise c.StopTest("no result file: the helper did not create it (write status: %s)" % text(status))
    session.save_bytes("readcheck_result.txt", result)
    session.say("Result saved: %d bytes, SHA-256 %s" % (len(result), sha256(result)[:16]))
    out["result_sha256"] = sha256(result)
    out["result_bytes"] = len(result)
    head = re.match(rb"readcheck 1\b", result)
    done = re.search(rb"== done, bytes written before this line: (\d+)\n\Z", result)
    out["header_ok"] = bool(head)
    out["complete"] = bool(done) and int(done.group(1)) == done.start(1)
    out["sections"] = [m.group(0).decode() for m in re.finditer(rb"^== \S+ .*$", result, re.M)]
    out["problems"] = len(re.findall(rb"^!! ", result, re.M))
    session.say("Header %s, %s, %d sections, %d problems"
                % ("ok" if out["header_ok"] else "NOT ok",
                   "complete" if out["complete"] else "NOT complete",
                   len(out["sections"]), out["problems"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list what would be sent (no camera needed)")
    ap.add_argument("--go", action="store_true", help="run against the real camera")
    ap.add_argument("--fetch-result", action="store_true", help="only fetch an existing result file (no library sent)")
    ap.add_argument("--remove-only", action="store_true", help="only delete a leftover library")
    ap.add_argument("--firmware-shown", help="the version the camera's menu shows (must be 1.02)")
    a = ap.parse_args()

    lib = library()
    print("Library: %s, %d bytes, SHA-256 %s" % (CHECK_SO.name, len(lib), CHECK_SHA))

    if a.dry_run:
        print("DRY RUN — nothing is sent to any device.")
        print("Steps that would happen:")
        print("  1. read DeviceInfo.xml — must equal the 1.02 firmware file")
        print("  2. read /proc/cmdline — save for AVCAM_PHYS / AVCAM_RESERVE discovery")
        print("  3. check /tmp/jiritsu/libJit.so does not exist")
        print("  4. check /tmp_wbshd/readcheck_result.txt does not exist")
        print("  5. check /tmp/jbusy does not exist")
        print("  6. select /tmp/jiritsu/libJit.so and write the library (%d bytes, pinned by SHA-256)" % len(lib))
        print("  7. delete /tmp/jiritsu/libJit.so and confirm it is gone")
        print("  8. read /tmp_wbshd/readcheck_result.txt and save it")
        print()
        print("Service commands used (category 0x1001):")
        print("  SET_FILE_PATH  0x400F  — select a path")
        print("  GET_FILE2      0x4011  — read a file")
        print("  SET_FILE2      0x4010  — write a file (the library, once)")
        print("  FILE_DELETE2   0x4012  — delete a file (the library, once)")
        return

    if not a.go or a.firmware_shown != FIRMWARE:
        raise SystemExit("A live run needs --go and --firmware-shown %s. Nothing was sent." % FIRMWARE)
    if os.geteuid() != 0:
        raise SystemExit("macOS holds the camera's mass-storage driver. Run with sudo, or use the launcher. Nothing was sent.")

    c.EXPECTED_FIRMWARE = FIRMWARE
    PRIVATE_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    session_dir = PRIVATE_ROOT / ("ZVE10II_%s_check" % stamp)
    session_dir.mkdir(parents=True, exist_ok=False)

    class Session:
        def __init__(self):
            self.t0 = time.monotonic()
            self.events = []
            self.files = {}
            self.results = {"model": MODEL, "firmware": FIRMWARE, "library_sha256": CHECK_SHA,
                            "pc": {"platform": platform.platform(), "python": sys.version.split()[0]}}
            self.dir = session_dir

        def log(self, kind, **fields):
            event = {"t": round(time.monotonic() - self.t0, 4), "kind": kind}
            event.update(fields)
            self.events.append(event)
            return event

        def say(self, text):
            self.log("note", text=text)
            print(text, flush=True)

        def save_bytes(self, name, data):
            digest = sha256(data)
            self.files[name] = {"bytes": len(data), "sha256": digest}
            with (self.dir / name).open("xb") as out:
                out.write(data)
            self.log("file_saved", name=name, bytes=len(data), sha256=digest)
            return digest

        def finish(self, status, error=None):
            manifest = {"model": MODEL, "firmware": FIRMWARE, "status": status, "error": error,
                        "library_sha256": CHECK_SHA, "files": self.files, "results": self.results}
            (self.dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
            with (self.dir / "transcript.jsonl").open("w", encoding="utf-8") as out:
                for event in self.events:
                    out.write(json.dumps(event) + "\n")
            print("Session folder: %s" % self.dir, flush=True)
            print("Status: %s%s" % (status, (" (%s)" % error) if error else ""), flush=True)

    session = Session()
    try:
        inner = service.connect(session)
        try:
            if a.fetch_result:
                def body_fetch(camera):
                    out = session.results["zve10ii"] = {"library_sent": False, "mode": "fetch-result"}
                    known_answer(session, camera)
                    session.say("Reading /proc/cmdline")
                    there, cmdline = read(camera, CMDLINE_PATH)
                    if there and len(cmdline) > 0:
                        session.save_bytes("proc_cmdline.txt", cmdline)
                        session.say("  /proc/cmdline: %d bytes saved" % len(cmdline))
                    else:
                        session.say("  /proc/cmdline: %s" % ("empty (0 bytes)" if there else "not available"))
                    there, result = read(camera, RESULT_PATH)
                    if not there or len(result) == 0:
                        raise c.StopTest("no result file on the camera (or empty)")
                    session.save_bytes("readcheck_result.txt", result)
                    out["result_sha256"] = sha256(result)
                    out["result_bytes"] = len(result)
                    head = re.match(rb"readcheck 1\b", result)
                    done = re.search(rb"== done, bytes written before this line: (\d+)\n\Z", result)
                    out["header_ok"] = bool(head)
                    out["complete"] = bool(done) and int(done.group(1)) == done.start(1)
                    out["sections"] = [m.group(0).decode() for m in re.finditer(rb"^== \S+ .*$", result, re.M)]
                    out["problems"] = len(re.findall(rb"^!! ", result, re.M))
                    session.say("Result: %d bytes, SHA-256 %s" % (len(result), sha256(result)[:16]))
                    session.say("Header %s, %s, %d sections, %d problems"
                                % ("ok" if out["header_ok"] else "NOT ok",
                                   "complete" if out["complete"] else "NOT complete",
                                   len(out["sections"]), out["problems"]))
                service_session(session, inner, body_fetch, lib)
            elif a.remove_only:
                def body_remove(camera):
                    out = session.results["zve10ii"] = {"library_sent": False}
                    known_answer(session, camera)
                    remove(session, camera, out)
                service_session(session, inner, body_remove, lib)
            else:
                service_session(session, inner, lambda cam: body_run(session, cam, lib), lib)
        finally:
            time.sleep(3)
            c.print_pnp(session, "after the stop request")
            out = session.results.get("zve10ii", {})
            print("Library sent: %s. On the camera now: %s." % (
                "yes" if out.get("library_sent") else "no",
                {False: "no (confirmed)", True: "YES", None: "UNKNOWN"}[out.get("library_on_camera_after")]))
        session.finish("completed")
    except c.StopTest as exc:
        session.finish("stopped", str(exc))
    except Exception as exc:
        session.finish("failed", "%s: %s" % (type(exc).__name__, exc))
        raise
    finally:
        uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
        if uid and gid:
            for p in session_dir.rglob("*"):
                os.chown(p, int(uid), int(gid))
            os.chown(session_dir, int(uid), int(gid))


if __name__ == "__main__":
    main()
