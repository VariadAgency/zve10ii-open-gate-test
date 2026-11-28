"""Run a single diagnostic library on the ZVE10 II and fetch the result.

  sudo python3 -I zve10ii_diag_run.py --go --firmware-shown 1.02 libJit_zve10ii_dmm_diag.so
"""
import argparse, hashlib, os, struct, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
A6700_REPO = HERE.parent / "repos" / "a6700-open-gate-test"
_LOCAL_CT1 = HERE / "camera_tests" / "CT1_usb_first_contact"
if _LOCAL_CT1.is_dir():
    CT1_DIR = _LOCAL_CT1
    CT6_DIR = HERE / "camera_tests" / "CT6_memory_read_check"
else:
    CT1_DIR = A6700_REPO / "windows" / "tools" / "camera_tests" / "CT1_usb_first_contact"
    CT6_DIR = A6700_REPO / "windows" / "tools" / "camera_tests" / "CT6_memory_read_check"
_FW_REL = Path("firmware") / "entpackt" / "firmware.tar_unpacked" / "0700_part_image" / "dev"
FW_DIR = next((p / _FW_REL for p in (HERE.parent, HERE.parent.parent.parent) if (p / _FW_REL).is_dir()), HERE.parent / _FW_REL)

_USER_SITE = Path.home() / "Library" / "Python" / ("%d.%d" % sys.version_info[:2]) / "lib" / "python" / "site-packages"
if _USER_SITE.is_dir() and str(_USER_SITE) not in sys.path:
    sys.path.append(str(_USER_SITE))
sys.path.insert(0, str(CT1_DIR))
sys.path.insert(0, str(CT6_DIR))
import ct1_common as c
import ct1_stage2_service as service

FIRMWARE = "1.02"
DEVICE_INFO = FW_DIR / "nflasha15_unpacked" / "share" / "pmbp" / "DeviceInfo.xml"
KNOWN_PATH = b"../../usr/share/pmbp/DeviceInfo.xml"
LIB_PATH = b"/tmp/jiritsu/libJit.so"
WRITE_RESULT_PATH = b"../../tmp_wbshd/write_result.txt"
BUSY_PATH = b"../../tmp/jbusy"

SET_FILE_PATH = 0x400F
GET_FILE2 = 0x4011
SET_FILE2 = 0x4010
FILE_DELETE2 = 0x4012
ST_OK = 0
ST_NO_FILE = 0x10000006

def sha256(data): return hashlib.sha256(data).hexdigest()

def command(camera, code, payload):
    answer = camera._sendAdjustControlPacket(0x1001, code, payload)
    if len(answer) < 4: return None, b""
    return struct.unpack_from("<I", answer)[0], answer[4:]

def select(camera, path):
    status, _ = command(camera, SET_FILE_PATH, b"\x00" + path)
    if status not in (None, ST_OK):
        raise c.StopTest("selecting %s: 0x%08x" % (path.decode(), status))

def read_file(camera, path):
    select(camera, path)
    status, data = command(camera, GET_FILE2, b"\x00\xff\x00")
    if status == ST_OK: return True, data
    if status == ST_NO_FILE: return False, b""
    raise c.StopTest("reading %s: 0x%08x" % (path.decode(), status))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", required=True)
    ap.add_argument("--firmware-shown", required=True)
    ap.add_argument("library", help="path to .so file")
    args = ap.parse_args()

    if args.firmware_shown != FIRMWARE:
        raise SystemExit("firmware must be %s" % FIRMWARE)
    if os.geteuid() != 0:
        raise SystemExit("needs root")

    lib_path = Path(args.library)
    lib_data = lib_path.read_bytes()
    lib_sha = sha256(lib_data)
    print("Library: %s (%d bytes, SHA-256 %s)" % (lib_path.name, len(lib_data), lib_sha[:16]), flush=True)

    c.EXPECTED_FIRMWARE = FIRMWARE
    all_paths = (KNOWN_PATH, b"../../proc/cmdline", LIB_PATH, b"../../tmp_wbshd/readcheck_result.txt", WRITE_RESULT_PATH, BUSY_PATH)

    class FakeSession:
        def __init__(self):
            self.events = []
            self.results = {}
            self.t0 = time.monotonic()
        def log(self, kind, **fields):
            event = {"t": round(time.monotonic() - self.t0, 4), "kind": kind}
            event.update(fields)
            self.events.append(event)
            return event
        def say(self, msg):
            self.log("note", text=msg)
            print(msg, flush=True)

    session = FakeSession()
    inner = service.connect(session)

    from pmca.usb.sony import SonySenserAuthDevice, SonySenserCamera, SonySenserDevice
    driver = c.GuardedDriver(inner, session, "senser")
    auth = SonySenserAuthDevice(driver)

    print("Authenticating...", flush=True)
    auth.start()
    try:
        auth.authenticate()
        device = SonySenserDevice(driver)
        rules = {
            (c.PFUNC_ADJUST, 0x1001, SET_FILE_PATH): ("SET_FILE_PATH", lambda p: p[:1] == b"\x00" and p[1:] in all_paths),
            (c.PFUNC_ADJUST, 0x1001, GET_FILE2): ("GET_FILE2", lambda p: p == b"\x00\xff\x00"),
            (c.PFUNC_ADJUST, 0x1001, SET_FILE2): ("SET_FILE2", lambda p: p == b"\x00\xff\x00" + lib_data and sha256(p[3:]) == lib_sha),
            (c.PFUNC_ADJUST, 0x1001, FILE_DELETE2): ("FILE_DELETE2", lambda p: p == b"\x00\xff"),
        }
        class DiagGuard(c.ServiceGuard):
            def __init__(self, dev, sess, rule_list, big_size):
                super().__init__(dev, sess, rule_list)
                self._big = big_size
            def _send(self, pFunc, data, _oData):
                if len(data) > 0x1000 and len(data) != self._big:
                    raise c.GuardRefusal("unexpected %d-byte packet" % len(data))
                device = self._device
                header = struct.pack(c.SENSER_HEADER, len(data), pFunc, device._sequence, 0, 0, 0, 0)
                device.driver.write(header + bytes(data))
                response, out = c.read_service_answer(device.driver, device._sequence, self.session.log)
                device._sequence += 1
                return response, out
        DiagGuard(device, session, rules, len(lib_data) + 7)
        camera = SonySenserCamera(device)

        want = DEVICE_INFO.read_bytes()
        there, data = read_file(camera, KNOWN_PATH)
        if not there or data != want:
            raise SystemExit("DeviceInfo mismatch")
        print("DeviceInfo OK", flush=True)

        there, data = read_file(camera, LIB_PATH)
        if there and len(data) > 0:
            print("libJit.so found (%d bytes), removing..." % len(data), flush=True)
            select(camera, LIB_PATH)
            command(camera, FILE_DELETE2, b"\x00\xff")
            there2, _ = read_file(camera, LIB_PATH)
            if there2:
                raise SystemExit("could not remove old libJit.so")
            print("Old library removed", flush=True)

        there, _ = read_file(camera, BUSY_PATH)
        if there:
            raise SystemExit("jbusy exists")

        there, old = read_file(camera, WRITE_RESULT_PATH)
        if there and len(old) > 0:
            print("Removing old result (%d bytes)" % len(old), flush=True)
            select(camera, WRITE_RESULT_PATH)
            command(camera, FILE_DELETE2, b"\x00\xff")

        select(camera, LIB_PATH)
        print("Sending library...", flush=True)
        status, _ = command(camera, SET_FILE2, b"\x00\xff\x00" + lib_data)
        print("Write+load: 0x%08x" % (status or 0), flush=True)

        select(camera, LIB_PATH)
        command(camera, FILE_DELETE2, b"\x00\xff")
        there, chk = read_file(camera, LIB_PATH)
        print("Library removed: %s" % (not there or len(chk) == 0), flush=True)

        there, result = read_file(camera, WRITE_RESULT_PATH)
        if not there or len(result) == 0:
            print("!! No result file", flush=True)
        else:
            print("Result: %d bytes" % len(result), flush=True)
            out_path = HERE.parent / "camera_private" / ("dmm_diag_%s.txt" % time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(result)
            uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
            if uid and gid:
                os.chown(out_path, int(uid), int(gid))
            print("Saved to: %s" % out_path, flush=True)
            print("\n--- Result ---")
            print(result.decode("utf-8", errors="replace"))
    finally:
        auth.stop()
        print("Stop request sent", flush=True)


if __name__ == "__main__":
    main()
