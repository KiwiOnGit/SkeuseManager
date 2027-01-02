"""Skeuse graphics on the phone during an install (all best effort: an install never fails over them).

  - Restores (iOS 10.3.3, iOS 6): Apple's restore program draws the logo file in its restore ramdisk, so
    restore_image() gives the restore a temporary copy of the IPSW with the Skeuse logo in the erase
    RestoreRamDisk. The downloaded or built IPSW is left as it is.
  - Data step (SSH ramdisk): Screen draws our screens with the real progress of the data copy.

The ramdisk is patched with pyimg4 and Legacy iOS Kit's hfsplus, which work on macOS and Linux alike.
assets/phone-screen/README.md says where the files come from.
"""
import contextlib
import glob
import gzip
import hashlib
import os
import platform
import plistlib
import shutil
import subprocess
import tempfile
import zipfile

from . import core
from .core import StepError

ASSETS = os.path.join(core.APP_DIR, "assets", "phone-screen")
LOGOS = ["applelogo@2x.tga", "applelogo@3x.tga"]   # iPhone SE/6s, 6s Plus
VOLUME = 15000 * 4096  # whole blocks, or the backup volume header lands off the end
LABELS = {"storage": "Preparing storage", "data": "Copying your data", "fix": "Finishing touches",
          "restart": "Restarting"}
SCRATCH = """mount | grep -q ' on /mnt9 ' && exit 0
before=$(echo /dev/disk*)
d=$(/usr/sbin/hdik -nomount ram://262144); d=$(echo $d)
case " $before " in *" $d "*) echo "device $d already existed"; exit 1;; esac
case "$d" in /dev/disk[1-9]) ;; *) echo "unexpected device $d"; exit 1;; esac
/sbin/newfs_hfs -v scratch /dev/r${d#/dev/} && /sbin/mount_hfs $d /mnt9"""


# ---------------------------------------------------------------- restore ramdisk
def _hfsplus():
    """Legacy iOS Kit's hfsplus for this computer, or None."""
    from . import ramdisk
    d = ramdisk.kit_dir()
    if not d:
        return None
    if core.IS_MAC:
        sub = "macos"
    else:
        sub = os.path.join("linux", "arm64" if platform.machine() in ("aarch64", "arm64") else "x86_64")
    p = os.path.join(d, "bin", sub, "hfsplus")
    return p if os.path.exists(p) else None


def _replace_logos(raw, hfsplus):
    """raw: HFS volume bytes. Returns the volume grown, with our logo files in place."""
    with tempfile.TemporaryDirectory() as t:
        vol = os.path.join(t, "vol")
        with open(vol, "wb") as f:
            f.write(raw)

        def hf(*args):
            p = subprocess.run([hfsplus, vol, *args], capture_output=True, text=True, errors="replace", timeout=120)
            if p.returncode:
                raise StepError("hfsplus %s: %s" % (" ".join(args), (p.stdout + p.stderr)[-200:]))

        hf("grow", str(VOLUME))
        for name in LOGOS:
            path = "/usr/share/progressui/" + name
            hf("rm", path)
            hf("add", os.path.join(ASSETS, name), path)
            hf("chmod", "100644", path)
            hf("chown", "0:0", path)
            back = os.path.join(t, name)
            hf("extract", path, back)
            with open(back, "rb") as a, open(os.path.join(ASSETS, name), "rb") as b:
                if a.read() != b.read():
                    raise StepError(name + " did not read back from the ramdisk")
        with open(vol, "rb") as f:
            return f.read()


def patch_ramdisk(dmg, hfsplus):
    """Apple's restore ramdisk IM4P -> the same with the Skeuse logo. Raises on anything unexpected."""
    import pyimg4
    img = pyimg4.IM4P(dmg)
    if img.fourcc != "rdsk":
        raise StepError("unexpected ramdisk format")
    raw = img.payload.output().data
    if raw[1024:1026] != b"HX":
        raise StepError("unexpected ramdisk volume")
    return pyimg4.IM4P(fourcc="rdsk", description=img.description, payload=_replace_logos(raw, hfsplus)).output()


def patch_ipsw(ipsw, out, hfsplus):
    """Copy `ipsw` to `out` with our logo in the erase RestoreRamDisk and its Digest in BuildManifest."""
    with zipfile.ZipFile(ipsw) as z:
        man = plistlib.loads(z.read("BuildManifest.plist"))
        names = {bi["Manifest"]["RestoreRamDisk"]["Info"]["Path"] for bi in man["BuildIdentities"]
                 if bi["Info"].get("RestoreBehavior") == "Erase"}
        if len(names) != 1:
            raise StepError("expected one erase restore ramdisk, found %d" % len(names))
        name = names.pop()
        dmg = patch_ramdisk(z.read(name), hfsplus)
        for bi in man["BuildIdentities"]:
            e = bi["Manifest"].get("RestoreRamDisk")
            if e and e["Info"]["Path"] == name:
                if len(e["Digest"]) != 20:
                    raise StepError("unexpected digest type")
                e["Digest"] = hashlib.sha1(dmg).digest()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, allowZip64=True) as o:
            o.writestr("BuildManifest.plist", plistlib.dumps(man))
            for zi in z.infolist():
                if zi.filename in ("BuildManifest.plist", name) or zi.filename.endswith("/"):
                    continue
                with z.open(zi) as src, o.open(zi.filename, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 22)
            o.writestr(name, dmg)


@contextlib.contextmanager
def restore_image(c, ipsw):
    """The IPSW to hand to the restore: a copy with our logo, deleted afterwards, or `ipsw` itself."""
    use, tmp = ipsw, None
    if not os.environ.get("SKEUSE_NO_SCREEN"):
        try:
            from . import ramdisk
            ramdisk.install_kit(None, c.cancel)   # hfsplus; the data step needs the kit anyway
            hfsplus = _hfsplus()
            if not hfsplus:
                raise StepError("hfsplus not found")
            folder = os.path.join(core.DATA, "work", "screen")
            os.makedirs(folder, exist_ok=True)
            if shutil.disk_usage(folder).free < os.path.getsize(ipsw) + (2 << 30):
                raise StepError("not enough free disk space for a second copy of the image")
            tmp = os.path.join(folder, os.path.basename(ipsw))
            patch_ipsw(ipsw, tmp, hfsplus)
            use = tmp
            c.log("Screen: Skeuse logo added to the restore image.")
        except core.Cancelled:
            raise
        except Exception as e:
            c.log("Screen: using the plain restore image (%s)" % (e,))
    try:
        yield use
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


# ---------------------------------------------------------------- data step (SSH ramdisk)
class Screen:
    """Draws on the phone over the ramdisk's SSH. Every method swallows its errors: drawing is optional."""

    def __init__(self, log):
        self.log = log
        self.rd = self.ch = self.out = self.shown = self.size = None
        self.sent = set()

    def _reply(self):
        while True:
            line = self.out.readline().strip()
            if not line:
                raise StepError("the screen program stopped")
            if not line.startswith("step "):
                return line

    def start(self, rd):
        """rd: a connected Ramdisk. Shows the first screen if the phone lets us."""
        if os.environ.get("SKEUSE_NO_SCREEN"):
            return
        try:
            rc, out = rd.run(SCRATCH, timeout=60)
            if rc:
                raise StepError("no scratch disk: " + out.strip())
            if not rd._put("/mnt9/skscreen", open(os.path.join(ASSETS, "skscreen"), "rb").read()):
                raise StepError("program upload failed")
            rd.run("chmod 755 /mnt9/skscreen", timeout=15)
            self.ch = rd.ssh.open_session()
            self.ch.set_combine_stderr(True)
            self.ch.settimeout(20)
            self.ch.exec_command("/mnt9/skscreen")
            self.out = self.ch.makefile("r")
            first = self._reply()
            w, h = first.split()[2:4] if first.startswith("ok size") else ("", "")
            if f"{w}x{h}" not in {x.split("-")[0] for x in self._pictures()}:
                raise StepError("no pictures for " + first)
            self.size = f"{w}x{h}"
            self.rd = rd
            self.show(0, "storage")
        except Exception as e:
            self.stop(e)

    @staticmethod
    def _pictures():
        return sorted(os.path.basename(f)[:-8] for f in glob.glob(os.path.join(ASSETS, "*.bgra.gz")))

    def show(self, percent, name):
        if not self.ch or self.shown == (percent, name):
            return
        try:
            key = f"{self.size}-{name}"
            if key not in self.sent:
                data = gzip.decompress(open(os.path.join(ASSETS, key + ".bgra.gz"), "rb").read())
                if not self.rd._put(f"/mnt9/{key}.bgra", data):
                    raise StepError("picture upload failed")
                self.sent.add(key)
            self.ch.sendall(f"{percent} /mnt9/{key}.bgra\n".encode())
            answer = self._reply()
            if answer != "ok drawn":
                raise StepError(answer)
            if not self.shown or self.shown[1] != name:
                self.log("Screen: " + LABELS.get(name, name))
            self.shown = (percent, name)
        except Exception as e:
            self.stop(e)

    def stop(self, why=None):
        if why is not None and self.log:
            self.log("Screen: drawing off, the install continues (%s)" % (why,))
        try:
            if self.ch:
                self.ch.close()
        except Exception:
            pass
        self.ch = self.out = self.rd = self.shown = None
