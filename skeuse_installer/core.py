# Skeuse Manager - core helpers: folders, downloads, USB detection, process runner.
# Pure standard library so the app starts on a machine with nothing installed.
import hashlib
import json
import os
import platform
import re
import select
import shutil
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data_dir():
    d = os.path.join(APP_DIR, "data")
    try:
        os.makedirs(d, exist_ok=True)
        t = os.path.join(d, ".w")
        open(t, "w").close()
        os.remove(t)
        return d
    except OSError:  # read-only install (e.g. mounted image): keep data in the user's home
        d = os.path.join(os.path.expanduser("~"), ".skeuse-installer")
        os.makedirs(d, exist_ok=True)
        return d


DATA = _data_dir()
# The Skeuse source tree: downloaded from the Skeuse GitHub release by build.fetch_release (SKEUSE_REPO overrides it).
REPO = os.environ.get("SKEUSE_REPO") or os.path.join(DATA, "skeuse")
IPSW_DIR = os.path.join(DATA, "ipsw")
TOOLS_DIR = os.path.join(DATA, "turdus")
RECORDS_DIR = os.path.join(DATA, "activation")
LOG_DIR = os.path.join(DATA, "logs")
PYLIB = os.path.join(DATA, "pylib-%d.%d" % sys.version_info[:2])
for _d in (IPSW_DIR, TOOLS_DIR, RECORDS_DIR, LOG_DIR):
    os.makedirs(_d, exist_ok=True)
if os.path.isdir(PYLIB) and PYLIB not in sys.path:
    sys.path.insert(0, PYLIB)

IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")


class Cancelled(Exception):
    pass


class StepError(Exception):
    """A failure with a message that is safe to show a non-technical user."""


# ---------------------------------------------------------------- state
class State:
    """Small JSON file so a closed app resumes where it stopped."""

    def __init__(self, path=os.path.join(DATA, "state.json")):
        self.path = path
        self.d = {}
        try:
            with open(path) as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            pass

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, k, v):
        self.d[k] = v
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.d, f, indent=1)
        os.replace(tmp, self.path)


# ---------------------------------------------------------------- downloads
def ssl_context():
    try:
        import certifi  # present once the helper libraries are installed
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "SkeuseManager/1.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
        return r.read()


def hash_file(path, algo, progress=None, cancel=None):
    h = hashlib.new(algo)
    size = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            if cancel and cancel.is_set():
                raise Cancelled()
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, size)
    return h.hexdigest()


def download(url, dest, algo=None, digest=None, progress=None, cancel=None, retries=6):
    """Resumable download to dest. progress(done, total, bytes_per_sec). Verifies digest if given."""
    if os.path.exists(dest) and digest:
        if hash_file(dest, algo, cancel=cancel) == digest:
            return dest
        os.remove(dest)
    part = dest + ".part"
    last_err = None
    for attempt in range(retries):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "SkeuseManager/1.0"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=30, context=ssl_context()) as r:
                if have and r.status != 206:  # server ignored Range
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                mode = "ab" if have else "wb"
                t0, b0 = time.time(), have
                with open(part, mode) as f:
                    while True:
                        if cancel and cancel.is_set():
                            raise Cancelled()
                        chunk = r.read(1 << 18)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if progress:
                            dt = max(time.time() - t0, 0.001)
                            progress(have, total, (have - b0) / dt)
            break
        except Cancelled:
            raise
        except Exception as e:  # network blip: wait and resume
            last_err = e
            time.sleep(min(2 * (attempt + 1), 10))
    else:
        raise StepError(f"Download failed ({last_err}). Check your internet connection and try again.")
    if digest:
        got = hash_file(part, algo, cancel=cancel)
        if got != digest:
            os.remove(part)
            raise StepError("The downloaded file is corrupt (checksum mismatch). Please try again.")
    os.replace(part, dest)
    return dest


def safe_extract_tar_obj(t, dest):
    base = os.path.realpath(dest)
    for m in t.getmembers():
        tgt = os.path.realpath(os.path.join(dest, m.name))
        if tgt != base and not tgt.startswith(base + os.sep):
            raise StepError("Archive contains an unsafe path.")
        if m.issym() or m.islnk():
            link = os.path.realpath(os.path.join(os.path.dirname(tgt), m.linkname))
            if not link.startswith(base + os.sep):
                raise StepError("Archive contains an unsafe link.")
        if m.isdev():
            raise StepError("Archive contains a device file.")
    t.extractall(dest)


def safe_extract_tar(path, dest):
    with tarfile.open(path) as t:
        safe_extract_tar_obj(t, dest)


# ---------------------------------------------------------------- USB
APPLE_VID = 0x05AC
PID_DFU, PID_RECOVERY = 0x1227, 0x1281


def apple_usb_devices():
    """[(pid, serial)] for every Apple USB device. No root, no libraries."""
    out = []
    if IS_LINUX:
        base = "/sys/bus/usb/devices"
        try:
            names = os.listdir(base)
        except OSError:
            return out
        for n in names:
            p = os.path.join(base, n)
            try:
                vid = int(open(os.path.join(p, "idVendor")).read().strip(), 16)
                if vid != APPLE_VID:
                    continue
                pid = int(open(os.path.join(p, "idProduct")).read().strip(), 16)
                try:
                    ser = open(os.path.join(p, "serial")).read().strip()
                except OSError:
                    ser = ""
                out.append((pid, ser))
            except (OSError, ValueError):
                continue
    elif IS_MAC:
        try:
            txt = subprocess.run(["ioreg", "-p", "IOUSB", "-l", "-w0"], capture_output=True, text=True, timeout=10).stdout
        except Exception:
            return out
        for blk in re.split(r"\+-o ", txt)[1:]:
            v = re.search(r'"idVendor" = (\d+)', blk)
            p = re.search(r'"idProduct" = (\d+)', blk)
            if not (v and p) or int(v.group(1)) != APPLE_VID:
                continue
            s = re.search(r'"USB Serial Number" = "([^"]*)"', blk)
            out.append((int(p.group(1)), s.group(1) if s else ""))
    return out


def device_mode():
    """'dfu' | 'pwned-dfu' | 'recovery' | 'normal' | None"""
    mode = None
    for pid, ser in apple_usb_devices():
        if pid == PID_DFU:
            return "pwned-dfu" if "PWND" in ser else "dfu"
        if pid == PID_RECOVERY:
            mode = "recovery"
        elif mode is None and 0x1290 <= pid <= 0x12AF:  # iPhone/iPad in normal mode
            mode = "normal"
    return mode


def _usbmux_list():
    """pymobiledevice3's `usbmux list` for phones in normal mode: [{ProductType, ProductVersion, ...}]."""
    code = "import sys;from pymobiledevice3.__main__ import main;sys.argv=['x','usbmux','list'];main()"
    try:
        out = subprocess.run([sys.executable, "-I", "-c", "import sys;sys.path.insert(0,%r);%s" % (PYLIB, code)],
                             capture_output=True, text=True, timeout=30).stdout
        return json.loads(out[out.index("["):])
    except Exception:
        return []


KNOWN_PRODUCT_TYPES = ("iPhone8,4", "iPhone8,1", "iPhone8,2")  # iPhone SE (1st gen), iPhone 6s, iPhone 6s Plus: see devices.py


def normal_product_type():
    """ProductType of a Skeuse-capable iPhone running normally, else None."""
    for d in _usbmux_list():
        if d.get("ProductType") in KNOWN_PRODUCT_TYPES:
            return d.get("ProductType")
    return None


def normal_ios_version(product_type=None):
    """ProductVersion of a Skeuse-capable iPhone (or of `product_type`) running normally, else None."""
    for d in _usbmux_list():
        if d.get("ProductType") == product_type or (product_type is None and d.get("ProductType") in KNOWN_PRODUCT_TYPES):
            return d.get("ProductVersion")
    return None


# ---------------------------------------------------------------- processes
BAR_LINE = re.compile(r"^(.*?)\s*\[[=> #.-]*\]\s*(\d{1,3}(?:\.\d+)?)\s*%$")     # Uploading [===   ]  6.1%
BAR_TEXT = re.compile(r"^(Uploading|Downloading)\s+(\d{1,3}(?:\.\d+)?)\s*%$")   # Uploading 100%
BAR_PART = re.compile(r"^(Uploading):\s*(\d+(?:\.\d+)?)\s*$")                   # Uploading:   0.4  (a part, 0.0 to 1.0)
RESTORE_PROGRESS = re.compile(r"^progress:\s*(\d+)\s+([0-9.]+)\s*$")            # progress: 2 0.440045 (stage, part)


def bar_line(s):
    """(label, percent) if a tool's line redraws its progress bar, else None."""
    for rx, scale in ((BAR_LINE, 1), (BAR_TEXT, 1), (BAR_PART, 100)):
        m = rx.match(s)
        if m:
            return m.group(1), min(100.0, float(m.group(2)) * scale)
    return None


class Proc:
    """Run a command on a pty so tools print live (they buffer on plain pipes). Cancellable."""

    def __init__(self, cmd, cwd=None, env=None, on_line=None, cancel=None):
        import pty
        self.cmd, self.on_line, self.cancel = cmd, on_line, cancel
        m, s = pty.openpty()
        self.p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=s, stdout=s, stderr=s, start_new_session=True, close_fds=True)
        os.close(s)
        self.m = m
        self.lines = []

    def send(self, text):
        os.write(self.m, text.encode())

    def wait(self, timeout=None, watch=None, prompt_cb=None):
        """Pump output until exit. watch(line) may call self.send()."""
        buf = b""
        t0 = time.time()
        seen, idle = None, time.time()
        while True:
            if self.cancel and self.cancel.is_set():
                self.kill()
                raise Cancelled()
            if timeout and time.time() - t0 > timeout:
                self.kill()
                raise StepError("A tool took too long and was stopped.")
            r, _, _ = select.select([self.m], [], [], 0.2)
            if r:
                try:
                    data = os.read(self.m, 65536)
                except OSError:
                    data = b""
                if not data:
                    if self.p.poll() is not None:
                        break
                    time.sleep(0.05)
                    continue
                buf += data
                parts = re.split(rb"[\r\n]+", buf)
                buf = parts.pop()
                for ln in parts:
                    self._line(ln, watch)
            elif self.p.poll() is not None:
                break
            if prompt_cb and buf.strip():  # a prompt has no newline: act when output goes quiet
                if buf != seen:
                    seen, idle = buf, time.time()
                elif time.time() - idle > 1.2:
                    prompt_cb(re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", buf.decode("utf-8", "replace")).strip())
                    buf, seen = b"", None
        if buf.strip():
            self._line(buf, watch)
        try:
            os.close(self.m)
        except OSError:
            pass
        return self.p.wait()

    def _line(self, raw, watch):
        s = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw.decode("utf-8", "replace")).strip()
        if not s:
            return
        self.lines.append(s)
        if self.on_line:
            self.on_line(s)
        if watch:
            watch(s)

    def kill(self):
        import signal
        try:
            os.killpg(self.p.pid, signal.SIGTERM)
            time.sleep(0.5)
            os.killpg(self.p.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass


def which(name, extra=()):
    for d in list(extra) + os.environ.get("PATH", "").split(os.pathsep):
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def machine():
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "amd64" if m in ("x86_64", "amd64") else m
