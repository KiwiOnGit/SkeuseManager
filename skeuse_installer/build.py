# Skeuse Manager - builds the Skeuse (iOS 6.1.4 for iPhone SE, experimentally iPhone 6s) IPSW.
# Everything comes from the Skeuse GitHub release plus the user's own Apple firmware: the release holds the Skeuse tools and an
# overlay (Skeuse's own files and binary patches against iOS 6.1.4 / 10.2.1).
import gzip
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tarfile
import zipfile

from . import core, devices, toolchain
from .core import Proc, StepError

SKEUSE_REPO = "KiwiOnGit/Skeuse"
RELEASE = "v1.3.1"
RELEASE_URL = os.environ.get("SKEUSE_RELEASE_URL") or f"https://github.com/{SKEUSE_REPO}/releases/download/{RELEASE}/"

R = core.REPO
REL_DIR = os.path.join(core.DATA, "release")
WORK = os.path.join(core.DATA, "work")
KEYS_FILE = os.path.join(R, "docs", "keys_6.1.4_iPhone5,1.txt")
KEYS_FILE_7 = os.path.join(R, "docs", "keys_7.1.2_iPhone5,1.txt")
STOCK_DMG = os.path.join(WORK, "ios6_rootfs_decrypted.dmg")
STOCK_DMG_7 = os.path.join(WORK, "ios7_rootfs_decrypted.dmg")
IOS10_DMG = os.path.join(WORK, "ios10_os.dmg")          # the SE's 10.2.1 system: the overlay's base, for every phone
MNT6, MNT7, MNT10 = os.path.join(WORK, "mnt_ios6"), os.path.join(WORK, "mnt_ios7"), os.path.join(WORK, "mnt_ios10")
MNT10_DEV = os.path.join(WORK, "mnt_ios10_dev")         # the phone's own 10.2.1 system, when that is not the SE's
STAGE = os.path.join(WORK, "stage")
STAGE_7 = os.path.join(WORK, "stage_ios7")
KERNEL_IM4P = os.path.join(WORK, "kernelcache.skeuse.n69")
KERNEL_IM4P_U = os.path.join(WORK, "kernelcache.skeuse.n69u")
KERNEL_IM4P_7 = os.path.join(WORK, "kernelcache.skeuse.ios7.n69")
KERNEL_IM4P_7_U = os.path.join(WORK, "kernelcache.skeuse.ios7.n69u")
OUT_IPSW = os.path.join(core.IPSW_DIR, "SkeuSE_iPhoneSE_iOS6_14D27.ipsw")
OUT_IPSW_7 = os.path.join(core.IPSW_DIR, "SkeuSE_iPhoneSE_iOS7_14D27.ipsw")
DATA_TAR_7 = os.path.join(WORK, "ios7_data.tar")
FLASH_OUT = os.path.join(R, "work", "flash")            # root.tar + data.tar from build_flash_image.py
ROOT_TAR = os.path.join(FLASH_OUT, "root.tar")
DATA_TAR = os.path.join(FLASH_OUT, "data.tar")
BUILD_REV = "4-" + RELEASE
REV_FILE = OUT_IPSW + ".rev"


def kernel_im4p(dev, board):
    return os.path.join(WORK, "kernelcache.skeuse." + dev.board_short(board))


def out_ipsw(dev=None):
    dev = dev or devices.current()
    return OUT_IPSW if dev is devices.SE else os.path.join(core.IPSW_DIR, f"SkeuSE_iPhone{dev.key}_iOS6_14D27.ipsw")


def tools_digest():
    """Short digest of the Skeuse checkout's tools/ tree (own tree only)."""
    h = hashlib.sha1()
    root = os.path.join(R, "tools")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")) or name == ".DS_Store":
                continue
            path = os.path.join(dirpath, name)
            if not os.path.isfile(path):
                continue
            h.update(os.path.relpath(path, root).encode() + b"\0")
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            h.update(b"\0")
    return h.hexdigest()[:12]


def build_rev(dev=None):
    dev = dev or devices.current()
    rev = BUILD_REV
    if dev is not devices.SE:
        # Invalidate cached 6s images built before the display controls, linen and Weather layout fixes.
        pins = "".join(k[3][:8] for k in dev.kernels.values() if len(k) >= 4)
        rev = f"{BUILD_REV}-{dev.key}-{pins}-display3"
    if own_tree():
        # SKEUSE_REPO: the IPSW is built from that checkout's tools, so a change to them must rebuild it.
        rev += "-t" + tools_digest()
    return rev


def own_tree():
    """True when SKEUSE_REPO points at a Skeuse checkout of the user's: use it as it is, never replace it."""
    return bool(os.environ.get("SKEUSE_REPO"))


def env():
    e = dict(os.environ)
    e["PYTHONPATH"] = core.PYLIB + os.pathsep + e.get("PYTHONPATH", "")
    e["COPYFILE_DISABLE"] = "1"
    return e


PURE = not core.IS_MAC or bool(os.environ.get("SKEUSE_PURE"))   # unpack/write the images in Python (always on Linux)


def can_build():
    """(ok, reason). macOS uses hdiutil/asr; Linux unpacks and writes the images in Python (tools/hfsx.py, hfswriter.py, dmgio.py)."""
    if not (core.IS_MAC or core.IS_LINUX):
        return False, "Building the iOS 6 image needs macOS or Linux."
    return True, ""


def find_built_ipsw(dev=None):
    out = out_ipsw(dev)
    if not (os.path.exists(out) and os.path.getsize(out) > 1 << 30):
        return None
    try:
        return out if open(out + ".rev").read().strip() == build_rev(dev) else None
    except OSError:
        return None


def out_ipsw_7(dev=None):
    dev = dev or devices.current()
    return OUT_IPSW_7 if dev is devices.SE else os.path.join(core.IPSW_DIR, f"SkeuSE_iPhone{dev.key}_iOS7_14D27.ipsw")


def data_tar_7(dev=None):
    dev = dev or devices.current()
    return DATA_TAR_7 if dev is devices.SE else os.path.join(WORK, f"ios7_data.{dev.key}.tar")


def build_rev_7(dev=None):
    dev = dev or devices.current()
    if dev is devices.SE:
        return BUILD_REV
    h = hashlib.sha1()   # the 6s step lives in this app: a change to it must rebuild the image
    for name in sorted(os.listdir(devices.IOS7_6S)):
        path = os.path.join(devices.IOS7_6S, name)
        if os.path.isfile(path) and not name.startswith("."):
            h.update(name.encode() + b"\0" + open(path, "rb").read())
    return f"{BUILD_REV}-{dev.key}-{h.hexdigest()[:12]}"


def find_built_ipsw_7(dev=None):
    out = out_ipsw_7(dev)
    if not (os.path.exists(out) and os.path.getsize(out) > 1 << 30 and os.path.exists(data_tar_7(dev))):
        return None
    try:
        return out if open(out + ".rev").read().strip() == build_rev_7(dev) else None
    except OSError:
        return None


# ---------------------------------------------------------------- the Skeuse release
def fetch_release(log, progress=None, cancel=None, release=None, release_url=None, ios7=False):
    """Download and verify the tools + overlay + kernel patch of a Skeuse release; unpack the tools into R."""
    rel = release or RELEASE
    url = release_url or (f"https://github.com/{SKEUSE_REPO}/releases/download/{rel}/" if release else RELEASE_URL)
    stamp = os.path.join(R, ".release")
    os.makedirs(REL_DIR, exist_ok=True)
    meta_path = os.path.join(REL_DIR, "release.json")
    log(f"Getting Skeuse {rel} from github.com/{SKEUSE_REPO}...")
    core.download(url + "release.json", meta_path, cancel=cancel)
    meta = json.load(open(meta_path))
    files = {}
    keys = ("tools", "overlay_ios7", "kernel_ios7", "kernel_ios7_n69u") if ios7 else ("tools", "overlay", "kernel", "kernel_n69u", "kernel_n71", "kernel_n71m")
    for key in keys:
        if key not in meta:
            if key in ("kernel_n69u", "kernel_n71", "kernel_n71m", "kernel_ios7_n69u"):   # optional / newer release deltas
                continue
            raise StepError(f"Skeuse release {rel} does not include {key}.")
        a = meta[key]
        files[key] = core.download(url + a["name"], os.path.join(REL_DIR, a["name"]), "sha256", a["sha256"], progress, cancel)
    req_key = KEYS_FILE_7 if ios7 else KEYS_FILE
    if own_tree():   # a Skeuse checkout (SKEUSE_REPO): its tools are used as they are; deleting it would lose the user's work
        if not (os.path.isdir(os.path.join(R, "tools")) and os.path.exists(req_key)):
            raise StepError(f"SKEUSE_REPO={R} does not look like a Skeuse checkout (tools/ or {os.path.relpath(req_key, R)} missing).")
        log(f"Using the Skeuse tools in {R} (SKEUSE_REPO), not the release's.")
    elif not (os.path.exists(stamp) and open(stamp).read().strip() == meta["tools"]["sha256"] and os.path.exists(req_key)):
        shutil.rmtree(R, ignore_errors=True)
        os.makedirs(R)
        core.safe_extract_tar(files["tools"], R)
        open(stamp, "w").write(meta["tools"]["sha256"])
    return files


# ---------------------------------------------------------------- Apple firmware
def _os_dmg_to(ipsw, dest, log, what):
    """Copy the 10.2.1 system image (unencrypted from iOS 10 on) out of an IPSW, once."""
    if os.path.exists(dest):
        return dest
    with zipfile.ZipFile(ipsw) as z:
        bm = plistlib.loads(z.read("BuildManifest.plist"))
        os_dmg = bm["BuildIdentities"][0]["Manifest"]["OS"]["Info"]["Path"]
        log(f"Unpacking the {what} system image...")
        with z.open(os_dmg) as src, open(dest + ".tmp", "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 22)
    os.replace(dest + ".tmp", dest)
    return dest


def _stock_kernels(ipsw10, dev, log):
    """{board: stock kernelcache IM4P} for every board of `dev` that the IPSW carries."""
    with zipfile.ZipFile(ipsw10) as z:
        bm = plistlib.loads(z.read("BuildManifest.plist"))
        kcs = {bi["Info"]["DeviceClass"]: bi["Manifest"]["KernelCache"]["Info"]["Path"] for bi in bm["BuildIdentities"]}
        kp = {}
        for board in dev.boards:
            if board in kcs:
                # the SE keeps its old names (phone_update and older work folders use them)
                name = {"n69ap": "kernelcache.stock", "n69uap": "kernelcache.stock.n69u"}.get(board, "kernelcache.stock." + board)
                kp[board] = os.path.join(WORK, name)
                with open(kp[board], "wb") as f:
                    f.write(z.read(kcs[board]))
    if not kp:
        raise StepError(f"{os.path.basename(ipsw10)} has no kernel for the {dev.short}. Is it the right IPSW?")
    return kp


def _ios10_parts(ipsw10, log, dev=None):
    """Stock kernelcaches of the phone's 10.2.1 IPSW; for the SE also unpack its system image (the overlay base)."""
    dev = dev or devices.current()
    os.makedirs(WORK, exist_ok=True)
    if dev is devices.SE:
        _os_dmg_to(ipsw10, IOS10_DMG, log, "iOS 10.2.1")
    return _stock_kernels(ipsw10, dev, log)


def _attach(dmg, mnt, owners, log):
    if os.path.isdir(os.path.join(mnt, "System")):
        return
    os.makedirs(mnt, exist_ok=True)
    cmd = ["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mnt] + (["-owners", "on"] if owners else []) + [dmg]
    log("$ " + " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    for line in (r.stdout + r.stderr).splitlines():
        log(line)
    if r.returncode != 0:
        raise StepError("Could not open the firmware image.\n" + r.stderr[-300:])


def _unpack(dmg, dest, sidecar, log, cancel):
    """Linux: unpack a firmware dmg as the current user. The owners macOS would show go to the sidecar JSON."""
    if os.path.isfile(dest + ".done"):
        return
    shutil.rmtree(dest, ignore_errors=True)
    log("Unpacking " + os.path.basename(dmg) + " ...")
    cmd = [sys.executable, os.path.join(R, "tools", "hfsx.py"), "extract", dmg, dest] + ([sidecar] if sidecar else [])
    p = Proc(cmd, env=env(), on_line=log, cancel=cancel)
    if p.wait(timeout=3600) != 0:
        raise StepError("Could not unpack the firmware image.\n" + "\n".join(p.lines[-4:]))
    open(dest + ".done", "w").close()


def _detach(mnt):
    if os.path.ismount(mnt):
        subprocess.run(["hdiutil", "detach", "-force", mnt], capture_output=True)


def _extract_stock_rootfs(ipsw6, log, keys_file=KEYS_FILE, dest_dmg=STOCK_DMG, label="iOS 6.1.4"):
    """Stock root filesystem from the downloaded IPSW, decrypted with its published key (owners/modes source)."""
    import plistlib
    import re as _re
    import zipfile
    key = _re.search(r"RootFSKey\s*=\s*([0-9a-f]{72})", open(keys_file).read())
    if not key:
        raise StepError(f"The {label} root key is missing from docs/.")
    sys.path.insert(0, core.PYLIB)
    sys.path.insert(0, os.path.join(R, "tools"))
    import vfdecrypt
    with zipfile.ZipFile(ipsw6) as z:
        rp = plistlib.loads(z.read("Restore.plist"))
        name = rp["SystemRestoreImages"]["User"]
        enc = os.path.join(core.DATA, name)
        log(f"Unpacking {name} from the {label} IPSW...")
        with z.open(name) as src, open(enc, "wb") as dst:
            while True:
                b = src.read(1 << 22)
                if not b:
                    break
                dst.write(b)
    os.makedirs(os.path.dirname(dest_dmg), exist_ok=True)
    log(f"Decrypting the {label} root filesystem...")
    vfdecrypt.decrypt_dmg(enc, dest_dmg + ".tmp", key.group(1))
    os.replace(dest_dmg + ".tmp", dest_dmg)
    os.remove(enc)


def _kernel_im4p(delta, kc_stock, dest, log, cancel):
    """Skeuse kernel (AMFI + camera + absinthed AES fix) as the IM4P the IPSW carries."""
    tools = os.path.join(R, "tools")
    body0, extra = os.path.join(WORK, "kernel.stock.raw"), os.path.join(WORK, "kernel.extra")
    raw, body = os.path.join(WORK, "kernel.skeuse.raw"), os.path.join(WORK, "kernel_body.raw")
    try:
        p = Proc([sys.executable, "-m", "pyimg4", "im4p", "extract", "-i", kc_stock, "-o", body0, "--extra", extra], env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=600) != 0:
            raise StepError("Could not read the iOS 10.2.1 kernel.\n" + "\n".join(p.lines[-4:]))
        p = Proc([sys.executable, os.path.join(tools, "overlay.py"), "kernel-apply", "--stock", body0, "--delta", delta, "--out", raw],
                 env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=600) != 0:
            raise StepError("Could not patch the kernel.\n" + "\n".join(p.lines[-4:]))
        data, ex = open(raw, "rb").read(), open(extra, "rb").read()
        if data[-len(ex):] != ex:
            raise StepError("The patched kernel does not end with the expected blob; refusing to pack it.")
        with open(body, "wb") as f:
            f.write(data[:-len(ex)])
        cmd = [sys.executable, "-m", "pyimg4", "im4p", "create", "-i", body, "-o", dest, "-f", "krnl",
               "-d", "KernelCacheBuilder-1162.30.1", "--lzss", "--extra", extra]
        p = Proc(cmd, env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=600) != 0 or not os.path.exists(dest):
            raise StepError("Could not package the kernel.\n" + "\n".join(p.lines[-4:]))
    finally:
        for tmp in (body0, extra, raw, body):
            try:
                os.remove(tmp)
            except OSError:
                pass


def stage_tree(files, ipsw6, ipsw10, dev, log, cancel, ipsw10_overlay=None, step=None):
    """Build the phone's system tree: unpack the stock images, apply the release overlay and the phone's hardware
    step into STAGE, then package it with build_flash_image.py (root.tar + data.tar in FLASH_OUT)."""
    step = step or (lambda *_: None)
    if not os.path.exists(STOCK_DMG):
        _extract_stock_rootfs(ipsw6, log)
    _os_dmg_to(ipsw10_overlay or ipsw10, IOS10_DMG, log, "iOS 10.2.1 (iPhone SE)")
    dev_dmg = None
    if dev.hw_step:
        dev_dmg = _os_dmg_to(ipsw10, os.path.join(WORK, f"ios10_os.{dev.key}.dmg"), log, f"iOS 10.2.1 ({dev.short})")
    stock_owners = os.path.join(WORK, "ios6_owners.json")
    try:
        if not PURE:
            _attach(STOCK_DMG, MNT6, True, log)
            _attach(IOS10_DMG, MNT10, False, log)
            if dev_dmg:
                _attach(dev_dmg, MNT10_DEV, False, log)
        else:
            _unpack(STOCK_DMG, MNT6, stock_owners, log, cancel)
            _unpack(IOS10_DMG, MNT10, None, log, cancel)
            if dev_dmg:
                _unpack(dev_dmg, MNT10_DEV, None, log, cancel)
        step("Packaging the Skeuse system")
        owners = os.path.join(WORK, "owners.json")
        p = Proc([sys.executable, os.path.join(R, "tools", "overlay.py"), "apply", "--overlay", files["overlay"], "--ios6", MNT6,
                  "--ios10", MNT10, "--stage", STAGE, "--owners", owners], env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=3600) != 0:
            raise StepError("Applying the Skeuse files failed.\n" + "\n".join(p.lines[-4:]))
        if dev.hw_step:
            step(f"Adding the {dev.short} hardware files")
            p = Proc([sys.executable, os.path.join(R, "tools", dev.hw_step), "--stage", STAGE, "--ios10", MNT10_DEV,
                      "--owners", owners], cwd=R, env=env(), on_line=log, cancel=cancel)
            if p.wait(timeout=3600) != 0:
                raise StepError(f"Adding the {dev.short} hardware files failed.\n" + "\n".join(p.lines[-4:]))
        p = Proc([sys.executable, os.path.join(R, "tools", "build_flash_image.py"), "--no-jb", "--staging", STAGE, "--owners", owners,
                  "--stock-mount", MNT6] + (["--stock-owners", stock_owners] if PURE else []),
                 cwd=R, env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=3600) != 0:
            raise StepError("Packaging the system files failed.\n" + "\n".join(p.lines[-4:]))
    finally:
        if not PURE:
            _detach(MNT6)
            _detach(MNT10)
            _detach(MNT10_DEV)
        else:
            for d in (MNT6, MNT10, MNT10_DEV):
                shutil.rmtree(d, ignore_errors=True)
                try:
                    os.remove(d + ".done")
                except OSError:
                    pass
        shutil.rmtree(STAGE, ignore_errors=True)
    return FLASH_OUT


# ---------------------------------------------------------------- final root manifest (hardware step included)
def root_tar_manifest(root_tar, log=None):
    """Manifest of a packaged root.tar (the final system tree on the phone): same entry shape as the release
    overlay's manifest (p, t, u, g, m, mt, h, s, l), plus a reader for the file data: {p: (offset, size)}."""
    entries, index = [], {}
    with tarfile.open(root_tar) as t:
        for m in t:
            p = m.name
            while p.startswith("./"):
                p = p[2:]
            p = p.lstrip("/")
            if p in ("", "."):
                continue  # the root directory itself is never rewritten
            e = {"p": p, "u": m.uid, "g": m.gid, "m": m.mode, "mt": int(m.mtime)}
            if m.isdir():
                e["t"] = "d"
            elif m.issym():
                e["t"] = "l"
                e["l"] = m.linkname
            elif m.islnk():
                e["t"] = "h"
                link = m.linkname
                while link.startswith("./"):
                    link = link[2:]
                e["l"] = link.lstrip("/")
            elif m.isreg():
                e["t"] = "f"
                h = hashlib.sha1()
                f = t.extractfile(m)
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                e["h"], e["s"] = h.hexdigest(), m.size
                e["how"] = "stage"
                index[p] = (m.offset_data, m.size)
            else:
                continue
            entries.append(e)
    if log:
        log(f"Manifest of the packaged system: {len(entries)} entries.")
    return {"version": 1, "entries": entries, "deletes": []}, index


class RootTar:
    """Reads file contents back out of a packaged root.tar (uncompressed tar)."""

    def __init__(self, path, index):
        self.path, self.index = path, index

    def read(self, p):
        off, size = self.index[p]
        with open(self.path, "rb") as f:
            f.seek(off)
            return f.read(size)


def final_manifest_paths(dev):
    base = os.path.join(WORK, f"final_manifest.{dev.key}")
    return base + ".json.gz", base + ".json"


def save_final_manifest(dev, log=None):
    """Keep the manifest of the final system tree (release overlay + hardware step) from the packaged root.tar, so a
    fresh install can record exactly what reached the phone."""
    if not os.path.exists(ROOT_TAR):
        return None
    man, _ = root_tar_manifest(ROOT_TAR)
    meta = {}
    try:
        meta = json.load(open(os.path.join(REL_DIR, "release.json")))
    except (OSError, ValueError):
        pass
    gz_path, meta_path = final_manifest_paths(dev)
    with open(gz_path + ".tmp", "wb") as f:
        with gzip.GzipFile(fileobj=f, mode="wb", compresslevel=6) as gz:
            gz.write(json.dumps(man, separators=(",", ":")).encode())
    os.replace(gz_path + ".tmp", gz_path)
    with open(meta_path + ".tmp", "w") as f:
        json.dump({"release": meta.get("version") or RELEASE, "device": dev.key,
                   "overlay_sha256": meta.get("overlay", {}).get("sha256"),
                   "tools_sha256": meta.get("tools", {}).get("sha256"),
                   "tools_digest": tools_digest() if own_tree() else None}, f, indent=1)
    os.replace(meta_path + ".tmp", meta_path)
    if log:
        log(f"Saved the final system manifest for the {dev.short} ({len(man['entries'])} entries).")
    return gz_path


def load_final_manifest(dev, release=None, meta=None):
    """The final system manifest saved by save_final_manifest for this phone (and release), or None.
    meta: the release's release.json; when given, a manifest made from another overlay or tools is ignored."""
    gz_path, meta_path = final_manifest_paths(dev)
    try:
        saved = json.load(open(meta_path))
    except (OSError, ValueError):
        return None
    if release and saved.get("release") != release:
        return None
    if meta is not None:
        if (saved.get("overlay_sha256") != meta.get("overlay", {}).get("sha256")
                or saved.get("tools_sha256") != meta.get("tools", {}).get("sha256")):
            return None
    if saved.get("tools_digest") != (tools_digest() if own_tree() else None):
        return None
    try:
        with gzip.open(gz_path, "rb") as f:
            return json.loads(f.read().decode())
    except (OSError, ValueError):
        return None


def build(ipsw10, ipsw6, log, step, cancel, progress=None, ipsw10_overlay=None, dev=None):
    """ipsw10: the phone's own 10.2.1 IPSW. ipsw10_overlay: the SE's 10.2.1 IPSW (the overlay's base); the same file on an SE."""
    dev = dev or devices.current()
    ok, why = can_build()
    if not ok:
        raise StepError(why)
    os.makedirs(WORK, exist_ok=True)
    step("Download Skeuse")
    files = fetch_release(log, progress, cancel)
    if dev.hw_step and not os.path.exists(os.path.join(R, "tools", dev.hw_step)):
        raise StepError(f"The {dev.short} build needs Skeuse tools newer than release {RELEASE}.\n"
                        "Set SKEUSE_REPO to a Skeuse checkout that has tools/" + dev.hw_step + ".")
    # other phones: find and verify their kernel deltas now, before the long steps (the SE's come with the release)
    deltas = {} if dev is devices.SE else {b: devices.kernel_delta(dev, b, files) for b in dev.boards}
    step("Unpacking iOS 6.1.4")
    if not os.path.exists(STOCK_DMG):
        _extract_stock_rootfs(ipsw6, log)
    kc_stock = _stock_kernels(ipsw10, dev, log)
    stage_tree(files, ipsw6, ipsw10, dev, log, cancel, ipsw10_overlay=ipsw10_overlay, step=step)
    if dev.hw_step:
        save_final_manifest(dev, log)
    step("Packaging the kernel (AMFI + camera + sign-in fix)")
    out = out_ipsw(dev)
    if dev is devices.SE:   # the arguments every Skeuse release's build_skeuse_ipsw.py takes
        _kernel_im4p(files["kernel"], kc_stock["n69ap"], KERNEL_IM4P, log, cancel)
        kern_args = ["--kernel-im4p", KERNEL_IM4P]
        if "kernel_n69u" in files and "n69uap" in kc_stock:
            _kernel_im4p(files["kernel_n69u"], kc_stock["n69uap"], KERNEL_IM4P_U, log, cancel)
            kern_args += ["--kernel-n69u-im4p", KERNEL_IM4P_U]
    else:                   # --kernel BOARD=IM4P: Skeuse tools newer than v1.1.2
        kern_args = []
        for board in dev.boards:
            if board not in kc_stock:
                continue
            _kernel_im4p(deltas[board], kc_stock[board], kernel_im4p(dev, board), log, cancel)
            kern_args += ["--kernel", f"{board}={kernel_im4p(dev, board)}"]
    step("Building the iOS 6 disk image (this is the long one)")
    p = Proc([sys.executable, os.path.join(R, "tools", "build_skeuse_ipsw.py"), "--stock-ipsw", ipsw10,
              "--out", out] + kern_args, cwd=R, env=env(), on_line=log, cancel=cancel)
    if p.wait(timeout=4 * 3600) != 0 or not os.path.exists(out):
        raise StepError("Building the Skeuse IPSW failed.\n" + "\n".join(p.lines[-4:]))
    open(out + ".rev", "w").write(build_rev(dev))
    try:
        os.remove(os.path.join(R, "work", "flash", "root.tar"))   # data.tar stays: the install rebuilds /var from it
    except OSError:
        pass
    return out


def _port_kernel_n69u(delta_n69, kc_n69, kc_n69u, out_delta, log, cancel):
    """Port an n69 kernel delta to n69u on the fly using tools/port_kernel_n69u.py (used when a release
    does not yet ship a prebuilt kernel_ios7_n69u delta)."""
    port_tool = os.path.join(R, "tools", "port_kernel_n69u.py")
    if not os.path.isfile(port_tool):
        return False
    raw69 = os.path.join(WORK, "kernel.stock.n69.raw")
    raw69u = os.path.join(WORK, "kernel.stock.n69u.raw")
    try:
        for src, dst in ((kc_n69, raw69), (kc_n69u, raw69u)):
            p = Proc([sys.executable, "-m", "pyimg4", "im4p", "extract", "-i", src, "-o", dst],
                     env=env(), on_line=log, cancel=cancel)
            if p.wait(timeout=600) != 0:
                return False
        p = Proc([sys.executable, port_tool, "--stock-n69", raw69, "--stock-n69u", raw69u,
                  "--delta", delta_n69, "--out", out_delta], env=env(), on_line=log, cancel=cancel)
        return p.wait(timeout=600) == 0 and os.path.exists(out_delta)
    finally:
        for tmp in (raw69, raw69u):
            try:
                os.remove(tmp)
            except OSError:
                pass


def build_ios7(ipsw10, ipsw7, log, step, cancel, progress=None, ipsw10_overlay=None, dev=None):
    """ipsw10: the phone's own 10.2.1 IPSW. ipsw10_overlay: the SE's 10.2.1 IPSW (the overlay's base); the same file on an SE."""
    dev = dev or devices.current()
    if not dev.ios7:
        raise StepError(f"iOS 7.1.2 is not available for the {dev.name}.")
    ok, why = can_build()
    if not ok:
        raise StepError(why)
    os.makedirs(WORK, exist_ok=True)
    step("Download Skeuse")
    files = fetch_release(log, progress, cancel, ios7=True)
    deltas = {} if dev is devices.SE else {b: devices.kernel_delta_7(dev, b) for b in dev.boards}
    step("Unpacking iOS 7.1.2")
    if not os.path.exists(STOCK_DMG_7):
        _extract_stock_rootfs(ipsw7, log, keys_file=KEYS_FILE_7, dest_dmg=STOCK_DMG_7, label="iOS 7.1.2")
    kc_stock = _stock_kernels(ipsw10, dev, log)
    _os_dmg_to(ipsw10_overlay or ipsw10, IOS10_DMG, log, "iOS 10.2.1 (iPhone SE)")
    dev_dmg = None
    if dev is not devices.SE:
        dev_dmg = _os_dmg_to(ipsw10, os.path.join(WORK, f"ios10_os.{dev.key}.dmg"), log, f"iOS 10.2.1 ({dev.short})")
    stock_owners = os.path.join(WORK, "ios7_owners.json")
    try:
        if not PURE:
            _attach(STOCK_DMG_7, MNT7, True, log)
            _attach(IOS10_DMG, MNT10, False, log)
            if dev_dmg:
                _attach(dev_dmg, MNT10_DEV, False, log)
        else:
            _unpack(STOCK_DMG_7, MNT7, stock_owners, log, cancel)
            _unpack(IOS10_DMG, MNT10, None, log, cancel)
            if dev_dmg:
                _unpack(dev_dmg, MNT10_DEV, None, log, cancel)
        step("Packaging the Skeuse system")
        owners = os.path.join(WORK, "owners_ios7.json")
        p = Proc([sys.executable, os.path.join(R, "tools", "overlay.py"), "apply", "--overlay", files["overlay_ios7"], "--ios6", MNT7,
                  "--ios10", MNT10, "--stage", STAGE_7, "--owners", owners], env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=3600) != 0:
            raise StepError("Applying the Skeuse iOS 7 files failed.\n" + "\n".join(p.lines[-4:]))
        marker = os.path.join(STAGE_7, ".file")   # mode 000 on iOS: the packager can't read it unless it runs as root
        if os.path.isfile(marker):
            os.chmod(marker, 0o600)               # only the staged copy; the image gets the mode in owners.json
        if dev is not devices.SE:
            step(f"Adding the {dev.short} hardware files")
            p = Proc([sys.executable, os.path.join(devices.IOS7_6S, "port_rootfs.py"), "--tools", os.path.join(R, "tools"),
                      "--stage", STAGE_7, "--ios10", MNT10_DEV, "--owners", owners], cwd=R, env=env(), on_line=log, cancel=cancel)
            if p.wait(timeout=3600) != 0:
                raise StepError(f"Adding the {dev.short} hardware files failed.\n" + "\n".join(p.lines[-4:]))
        p = Proc([sys.executable, os.path.join(R, "tools", "build_flash_image.py"), "--no-jb", "--staging", STAGE_7, "--owners", owners,
                  "--stock-mount", MNT7] + (["--stock-owners", stock_owners] if PURE else []),
                 cwd=R, env=env(), on_line=log, cancel=cancel)
        if p.wait(timeout=3600) != 0:
            raise StepError("Packaging the iOS 7 system files failed.\n" + "\n".join(p.lines[-4:]))
        shutil.copyfile(os.path.join(R, "work", "flash", "data.tar"), data_tar_7(dev))
    finally:
        if not PURE:
            _detach(MNT7)
            _detach(MNT10)
            _detach(MNT10_DEV)
        else:
            for d in (MNT7, MNT10, MNT10_DEV):
                shutil.rmtree(d, ignore_errors=True)
                try:
                    os.remove(d + ".done")
                except OSError:
                    pass
    shutil.rmtree(STAGE_7, ignore_errors=True)
    step("Packaging the kernel (AMFI + camera + sign-in fix)")
    if dev is devices.SE:
        _kernel_im4p(files["kernel_ios7"], kc_stock["n69ap"], KERNEL_IM4P_7, log, cancel)
        kern_args = ["--kernel-im4p", KERNEL_IM4P_7]
        if "n69uap" in kc_stock:
            delta_7u = files.get("kernel_ios7_n69u")
            if not delta_7u:
                ported = os.path.join(WORK, "skeuse-kernel-ios7-n69u.delta")
                if _port_kernel_n69u(files["kernel_ios7"], kc_stock["n69ap"], kc_stock["n69uap"], ported, log, cancel):
                    delta_7u = ported
                else:
                    log("Note: could not port the iOS 7 kernel to n69uap; n69u SE boards need a release with kernel_ios7_n69u.")
            if delta_7u:
                _kernel_im4p(delta_7u, kc_stock["n69uap"], KERNEL_IM4P_7_U, log, cancel)
                kern_args += ["--kernel-n69u-im4p", KERNEL_IM4P_7_U]
    else:
        kern_args = []
        for board in dev.boards:
            if board not in kc_stock:
                continue
            im4p = os.path.join(WORK, "kernelcache.skeuse.ios7." + dev.board_short(board))
            _kernel_im4p(deltas[board], kc_stock[board], im4p, log, cancel)
            kern_args += ["--kernel", f"{board}={im4p}"]
    out = out_ipsw_7(dev)
    step("Building the iOS 7 disk image (this is the long one)")
    p = Proc([sys.executable, os.path.join(R, "tools", "build_skeuse_ipsw.py"), "--stock-ipsw", ipsw10,
              "--out", out] + kern_args, cwd=R, env=env(), on_line=log, cancel=cancel)
    if p.wait(timeout=4 * 3600) != 0 or not os.path.exists(out):
        raise StepError("Building the Skeuse iOS 7 IPSW failed.\n" + "\n".join(p.lines[-4:]))
    open(out + ".rev", "w").write(build_rev_7(dev))
    try:
        os.remove(os.path.join(R, "work", "flash", "root.tar"))
    except OSError:
        pass
    return out
