# Skeuse Manager - in-place Skeuse OS updater (updates rootfs + kernel over the SSH ramdisk without erasing /var).
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

from . import build, core, devices, phone, ramdisk, restore, toolchain, updater
from .core import Cancelled, Proc, StepError

RELEASE_STAMP = "private/etc/skeuse-release.json"
MANIFEST_STAMP = "private/etc/skeuse-manifest.json.gz"
KERNEL_PATH = "System/Library/Caches/com.apple.kernelcaches/kernelcache"

# Paths on / that belong to this specific phone/user and must never be overwritten or deleted by an update.
PRESERVE_EXACT = {
    "private/etc/master.passwd",
    "private/etc/pwd.db",
    "private/etc/spwd.db",
    "private/etc/fstab",
    RELEASE_STAMP,
    MANIFEST_STAMP,
    KERNEL_PATH,
}
PRESERVE_PREFIXES = (
    "private/var/",
    "private/etc/ssh/ssh_host_",
    "System/Library/Caches/com.apple.factorydata",
)


def is_preserved(path):
    p = path.lstrip("/")
    if p == "private/var" or p in PRESERVE_EXACT:
        return True
    return any(p.startswith(pre) for pre in PRESERVE_PREFIXES)


def _sha1(data):
    return hashlib.sha1(data).hexdigest()


# ---------------------------------------------------------------- manifest helpers
def load_overlay_manifest(overlay_tar):
    """Return (raw_manifest, {path: entry}, deletes_list) for root entries only."""
    with tarfile.open(overlay_tar) as t:
        man = json.load(t.extractfile("manifest.json"))
    entries = {}
    for e in man.get("entries", []):
        p = e["p"].lstrip("/")
        if is_preserved(p):
            continue
        entries[p] = e
    deletes = [p.lstrip("/") for p in man.get("deletes", []) if not is_preserved(p)]
    return man, entries, deletes


def compact_manifest_bytes(man):
    """Compact gzipped root manifest saved on the phone for instant future diffs."""
    out_entries = []
    for e in man.get("entries", []):
        p = e["p"].lstrip("/")
        if is_preserved(p):
            continue
        c = {"p": p, "t": e["t"], "u": e["u"], "g": e["g"], "m": e["m"] & 0o7777}
        if "h" in e:
            c["h"] = e["h"]
        if "s" in e:
            c["s"] = e["s"]
        if "l" in e:
            c["l"] = e["l"]
        out_entries.append(c)
    compact = {
        "version": man.get("version", 1),
        "entries": out_entries,
        "deletes": [p.lstrip("/") for p in man.get("deletes", []) if not is_preserved(p)],
    }
    return gzip.compress(json.dumps(compact, separators=(",", ":")).encode(), compresslevel=6)


def _entry_key(e):
    return (e["t"], e["u"], e["g"], e["m"] & 0o7777, e.get("h"), e.get("l"))


def diff_manifests(old_man, new_man):
    """Compare old and new root manifests. Returns (to_write_entries, to_delete_paths)."""
    old_map = {e["p"].lstrip("/"): e for e in old_man.get("entries", []) if not is_preserved(e["p"])}
    new_map = {e["p"].lstrip("/"): e for e in new_man.get("entries", []) if not is_preserved(e["p"])}

    to_write = []
    for p, ne in new_map.items():
        oe = old_map.get(p)
        if oe is None or _entry_key(oe) != _entry_key(ne):
            to_write.append(ne)

    to_delete = set()
    for p, oe in old_map.items():
        if p not in new_map and oe["t"] != "d":
            to_delete.add(p)
    old_del = set(p.lstrip("/") for p in old_man.get("deletes", []))
    for p in new_man.get("deletes", []):
        p = p.lstrip("/")
        if not is_preserved(p) and p not in old_del and p not in new_map:
            to_delete.add(p)

    return to_write, sorted(to_delete)


# ---------------------------------------------------------------- ramdisk inspection
_LS_LINE = re.compile(r"^([dlcbps-])\S+\s+\d+\s+(\d+)\s+(\d+)\s+(\d+)\s+\S+\s+\S+\s+\S+\s+(.*)$")


def parse_ls_lnr(output, root="/mnt1"):
    """Parse `ls -lnR /mnt1` into {rel_path: (ftype, size, link_target)}."""
    res = {}
    cur = ""
    prefix = root.rstrip("/")
    for raw in output.splitlines():
        line = raw.rstrip("\r")
        if not line or line.startswith("total "):
            continue
        if line.endswith(":") and (line.startswith(prefix) or line == prefix + ":"):
            d = line[:-1]
            cur = d[len(prefix):].lstrip("/")
            continue
        m = _LS_LINE.match(line)
        if not m:
            continue
        ft, _, _, sz, rest = m.groups()
        link = None
        if ft == "l" and " -> " in rest:
            name, link = rest.split(" -> ", 1)
        else:
            name = rest
        if name in (".", ".."):
            continue
        rel = f"{cur}/{name}" if cur else name
        res[rel] = (ft, int(sz), link)
    return res


def fallback_diff_against_phone(rd, new_man, log):
    """When the phone has no saved manifest yet (v1.0.0-v1.1.1), inspect /mnt1 to pick what to update."""
    log("No previous update manifest on phone; scanning system partition...")
    rc, out = rd.run("ls -lnR /mnt1 2>/dev/null", timeout=180)
    on_phone = parse_ls_lnr(out, "/mnt1")
    log(f"Scanned {len(on_phone)} paths on the phone.")

    to_write = []
    dyld_candidates = []
    for e in new_man.get("entries", []):
        p = e["p"].lstrip("/")
        if is_preserved(p):
            continue
        t = e["t"]
        info = on_phone.get(p)
        if t == "d":
            if info is None or info[0] != "d":
                to_write.append(e)
        elif t == "l":
            if info is None or info[0] != "l" or info[2] != e["l"]:
                to_write.append(e)
        elif t == "h":
            if info is None:
                to_write.append(e)
        else:
            how = e.get("how")
            if "dyld_shared_cache" in p:
                dyld_candidates.append((e, info))
            elif how in ("whole", "delta", "stage"):
                to_write.append(e)
            else:
                # copy (stock iOS 10) or same (stock iOS 6): write if missing or wrong size
                if info is None or info[0] != "-" or info[1] != e.get("s"):
                    to_write.append(e)

    to_delete = []
    for p in new_man.get("deletes", []):
        p = p.lstrip("/")
        if is_preserved(p):
            continue
        info = on_phone.get(p)
        if info is not None and info[0] != "d":
            to_delete.append(p)

    return to_write, dyld_candidates, sorted(to_delete)


def _dyld_cache_matches(rd, path, new_data, phone_info):
    """Check whether a huge dyld_shared_cache on /mnt1 already matches new_data without reading all 830 MB."""
    if phone_info is None or phone_info[0] != "-" or phone_info[1] != len(new_data):
        return False
    remote = "/mnt1/" + path
    # Check 3 x 64 KB samples (start, middle, end) via dd; fast (~0.1s) and catches any rebuild/patch.
    bs = 65536
    size = len(new_data)
    offsets = [0, (size // 2) // bs * bs, max(0, (size - bs) // bs * bs)]
    for off in offsets:
        skip = off // bs
        rc, chunk = rd.run(f"dd if={shlex.quote(remote)} bs={bs} skip={skip} count=1 2>/dev/null", timeout=30, raw=True)
        if rc != 0 or chunk != new_data[off:off + len(chunk)] or len(chunk) == 0:
            return False
    return True


# ---------------------------------------------------------------- kernel update
def _extract_im4p_and_im4m(kc_bytes, work_dir, log, cancel):
    """Extract (im4p_bytes, im4m_bytes) from an IMG4 kernelcache, or (kc_bytes, None) if raw IM4P."""
    kc_path = os.path.join(work_dir, "phone_kc")
    with open(kc_path, "wb") as f:
        f.write(kc_bytes)
    im4p_path = os.path.join(work_dir, "phone_kc.im4p")
    im4m_path = os.path.join(work_dir, "phone_kc.im4m")
    p = Proc([sys.executable, "-m", "pyimg4", "img4", "extract", "-i", kc_path, "-p", im4p_path, "-m", im4m_path],
             env=build.env(), on_line=log, cancel=cancel)
    if p.wait(timeout=120) == 0 and os.path.exists(im4p_path) and os.path.exists(im4m_path):
        return open(im4p_path, "rb").read(), open(im4m_path, "rb").read()
    # Maybe it was stored as a bare IM4P
    if b"IM4P" in kc_bytes[:64]:
        return kc_bytes, None
    return None, None


def prepare_kernel_update(phone_kc_bytes, board, files, kc_stock, work_dir, log, cancel):
    """Build the new kernelcache IMG4 for `board`. Returns new bytes if changed, else None."""
    dev, _ = devices.by_model(board)
    dev = dev or devices.SE
    if dev is devices.SE:   # older releases carry only the n69 kernel; it is used for both SE boards then
        delta_key = "kernel_n69u" if (board == "n69uap" and "kernel_n69u" in files) else "kernel"
        stock_board = "n69uap" if (delta_key == "kernel_n69u" and "n69uap" in kc_stock) else "n69ap"
        delta = files[delta_key]
    else:
        delta, stock_board = devices.kernel_delta(dev, board, files), board
    new_im4p_path = os.path.join(work_dir, "new_kernel.im4p")
    build._kernel_im4p(delta, kc_stock[stock_board], new_im4p_path, log, cancel)
    new_im4p = open(new_im4p_path, "rb").read()

    if phone_kc_bytes:
        old_im4p, old_im4m = _extract_im4p_and_im4m(phone_kc_bytes, work_dir, log, cancel)
        if old_im4p is not None and hashlib.sha256(old_im4p).digest() == hashlib.sha256(new_im4p).digest():
            log("Kernel is already up to date.")
            return None
        if old_im4m is not None:
            im4m_path = os.path.join(work_dir, "phone_kc.im4m")
            out_img4 = os.path.join(work_dir, "new_kernel.img4")
            p = Proc([sys.executable, "-m", "pyimg4", "img4", "create", "-p", new_im4p_path, "-m", im4m_path, "-o", out_img4],
                     env=build.env(), on_line=log, cancel=cancel)
            if p.wait(timeout=120) != 0 or not os.path.exists(out_img4):
                raise StepError("Could not wrap the updated kernel with the phone's IMG4 manifest.")
            return open(out_img4, "rb").read()
    return new_im4p


# ---------------------------------------------------------------- materializing files
def _load_overlay_module():
    tools_dir = os.path.join(core.REPO, "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    if core.PYLIB not in sys.path:
        sys.path.insert(0, core.PYLIB)
    import overlay as ov
    return ov


def _materialize_entry(e, blobs, ios6_dir, ios10_dir, ov, stage=None):
    """Rebuild the raw bytes of a single regular file entry from the overlay + stock roots, or from the packaged
    system tree (how == 'stage', the final manifest of a phone with a hardware step)."""
    how = e["how"]
    if how == "stage":
        data = stage.read(e["p"])
    elif how == "whole":
        data = blobs[e["blob"]]
    elif how == "same":
        with open(os.path.join(ios6_dir, e["p"]), "rb") as f:
            data = f.read()
    else:
        root, rel = e["src"].split(":", 1)
        sp = os.path.join(ios10_dir if root == "ios10" else ios6_dir, rel)
        with open(sp, "rb") as f:
            src = f.read()
        data = src if how == "copy" else ov.apply_delta(src, blobs[e["blob"]])
    if _sha1(data) != e["h"]:
        raise StepError(f"Checksum mismatch while preparing {e['p']}.")
    return data


def build_update_tarball(to_write, dyld_candidates, overlay_tar, ios6_dir, ios10_dir, rd, is_hacktivated, log, cancel,
                         stage=None):
    """Build a gzipped tar containing only the changed/added root entries. Returns (tar_gz_path, large_paths, count)."""
    ov = _load_overlay_module()
    needed_blobs = set()
    for e in to_write + [d[0] for d in dyld_candidates]:
        if e["t"] == "f" and "blob" in e:
            needed_blobs.add(e["blob"])

    blobs = {}
    if needed_blobs:
        with tarfile.open(overlay_tar) as t:
            for m in t:
                if m.name.startswith("blobs/"):
                    bid = int(m.name[6:])
                    if bid in needed_blobs:
                        blobs[bid] = t.extractfile(m).read()

    # Check dyld_shared_cache candidates against the phone before including them
    actual_write = list(to_write)
    precomputed = {}
    for e, phone_info in dyld_candidates:
        if cancel.is_set():
            raise Cancelled()
        data = _materialize_entry(e, blobs, ios6_dir, ios10_dir, ov, stage)
        if _dyld_cache_matches(rd, e["p"], data, phone_info):
            log(f"Unchanged (skipped): {e['p']}")
        else:
            log(f"Changed: {e['p']} ({len(data) / 1e6:.1f} MB)")
            actual_write.append(e)
            precomputed[e["p"]] = data

    if not actual_write:
        return None, [], 0

    # Order: directories, regular files, symlinks, hard links (so hard-link targets exist first)
    order = {"d": 0, "f": 1, "l": 2, "h": 3}
    actual_write.sort(key=lambda e: (order.get(e["t"], 9), e["p"]))

    tmp_tar = tempfile.NamedTemporaryFile(prefix="skeuse-upd-", suffix=".tar.gz", delete=False)
    tmp_path = tmp_tar.name
    tmp_tar.close()
    large_paths = []

    try:
        with tarfile.open(tmp_path, "w:gz", compresslevel=3) as out:
            for idx, e in enumerate(actual_write):
                if cancel.is_set():
                    raise Cancelled()
                p = e["p"].lstrip("/")
                t = e["t"]
                ti = tarfile.TarInfo(p)
                ti.uid, ti.gid = e["u"], e["g"]
                ti.mode = e["m"] & 0o7777
                ti.mtime = e.get("mt", 0)
                if t == "d":
                    ti.type = tarfile.DIRTYPE
                    out.addfile(ti)
                elif t == "l":
                    ti.type = tarfile.SYMTYPE
                    ti.linkname = e["l"]
                    large_paths.append(p)  # unlink existing symlink/file first so BSD/GNU tar never hits EEXIST
                    out.addfile(ti)
                elif t == "h":
                    ti.type = tarfile.LNKTYPE
                    ti.linkname = e["l"].lstrip("/")
                    out.addfile(ti)
                else:
                    data = precomputed.pop(p, None)
                    if data is None:
                        data = _materialize_entry(e, blobs, ios6_dir, ios10_dir, ov, stage)
                    # Preserve hacktivation if lockdownd is being updated
                    if p == "usr/libexec/lockdownd" and is_hacktivated:
                        if data[phone.HACT_OFFSET:phone.HACT_OFFSET + 2] == phone.STOCK:
                            orig_ti = tarfile.TarInfo("usr/libexec/lockdownd.orig")
                            orig_ti.uid, orig_ti.gid, orig_ti.mode, orig_ti.size = ti.uid, ti.gid, ti.mode, len(data)
                            out.addfile(orig_ti, io.BytesIO(data))
                            buf = bytearray(data)
                            buf[phone.HACT_OFFSET:phone.HACT_OFFSET + 2] = phone.HACT
                            data = bytes(buf)
                            log("Preserved hacktivation patch on updated lockdownd.")
                    if len(data) > 10 * 1024 * 1024:
                        large_paths.append(p)
                    ti.size = len(data)
                    out.addfile(ti, io.BytesIO(data))
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    return tmp_path, large_paths, len(actual_write)


# ---------------------------------------------------------------- streaming to ramdisk
def _stream_file_to_ramdisk(rd, local_bytes, remote_path, progress=None, label="Uploading...", cancel=None):
    ch = rd.ssh.open_session()
    ch.settimeout(900)
    ch.exec_command(f"cat > {shlex.quote(remote_path)}")
    total = len(local_bytes)
    for i in range(0, total, 1 << 16):
        if cancel and cancel.is_set():
            raise Cancelled()
        ch.sendall(local_bytes[i:i + (1 << 16)])
        if progress and total:
            progress(int(i * 100 / total), label)
    ch.shutdown_write()
    while ch.recv(1 << 16):
        pass
    rc = ch.recv_exit_status()
    if rc != 0:
        raise StepError(f"Failed writing {remote_path} to the phone.")


def _resolve_var_links(rd, log):
    """Make /mnt1's absolute /var/... symlinks (Cydia stash) resolve on the ramdisk via the data partition.
    The ramdisk has no readlink/dirname, so link every /mnt2 entry into /private/var and let the chain resolve.
    If the ramdisk's /private/var is read-only (the links cannot be made), mount the data partition there instead."""
    check = ("for l in $(find /mnt1 -maxdepth 3 -type l 2>/dev/null); do t=$(ls -ld \"$l\" | sed 's/.* -> //'); "
             "case \"$t\" in /private/var/*|/var/*) "
             "[ -e \"$l\" ] && echo \"OK $l\" || echo \"BAD $l -> $t\";; esac; done")
    rd.run("mkdir -p /mnt2 /private/var; mount | grep -q ' on /mnt2 ' || /sbin/mount_hfs /dev/disk0s1s2 /mnt2 2>&1", timeout=60)
    rc, lnout = rd.run("for e in /mnt2/* /mnt2/.[!.]*; do [ -e \"$e\" ] || [ -L \"$e\" ] || continue; n=${e##*/}; "
                       "[ -e \"/private/var/$n\" ] || [ -L \"/private/var/$n\" ] || ln -s \"$e\" \"/private/var/$n\" 2>&1; done", timeout=60)
    rc, out = rd.run(check, timeout=120)
    bad = [x[4:] for x in out.splitlines() if x.startswith("BAD ")]
    if bad:
        log("Linking the data partition into /private/var failed (" + (lnout.strip().splitlines() or ["no error shown"])[0][:160]
            + "); mounting it there instead.")
        rd.run("umount /mnt2 2>&1; /sbin/mount_hfs /dev/disk0s1s2 /private/var 2>&1; "
               "mount | grep -q ' on /mnt2 ' || /sbin/mount_hfs /dev/disk0s1s2 /mnt2 2>&1", timeout=60)
        rc, out = rd.run(check, timeout=120)
        bad = [x[4:] for x in out.splitlines() if x.startswith("BAD ")]
    if bad:
        rc, diag = rd.run("ls -ld /var /private/var /private/var/mobile /mnt2/db/stash 2>&1; mount 2>&1 | grep -E ' on (/|/mnt2|/private/var) '", timeout=30)
        log("Link diagnostics:\n" + diag.strip())
        raise StepError("These links on the phone point outside the system partition and cannot be resolved, "
                        "so nothing was changed:\n" + "\n".join(bad[:8]))
    n = sum(1 for x in out.splitlines() if x.startswith("OK "))
    if n:
        log(f"Resolved {n} link(s) into /var.")
    rc, out = rd.run("ls /mnt1/Applications/ >/dev/null 2>&1 && echo FINE", timeout=30)
    if "FINE" not in out:
        raise StepError("The phone's /Applications folder cannot be opened from the recovery system, so nothing was changed.")


def _stream_tar_to_mnt1(rd, tar_gz_path, progress=None, cancel=None):
    total = os.path.getsize(tar_gz_path)
    ch = rd.ssh.open_session()
    ch.settimeout(1800)
    ch.exec_command("export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH; cd /mnt1 && gunzip -c | tar --numeric-owner -xpf - 2>&1; echo TAR_RC=$?")
    sent = 0
    with open(tar_gz_path, "rb") as f:
        while True:
            if cancel and cancel.is_set():
                raise Cancelled()
            chunk = f.read(1 << 16)
            if not chunk:
                break
            ch.sendall(chunk)
            sent += len(chunk)
            if progress and total:
                progress(int(sent * 100 / total), f"Updating system files ({sent / 1e6:.1f} / {total / 1e6:.1f} MB)...")
    ch.shutdown_write()
    out = b""
    while True:
        d = ch.recv(1 << 16)
        if not d:
            break
        out += d
    text = out.decode("utf-8", "replace").strip()
    if "TAR_RC=0" not in text:
        raise StepError("Applying the updated files on the phone failed.\n" + text[-400:])


# ---------------------------------------------------------------- fresh install stamp
def stamp_files(release_version, log, dev=None):
    """The (phone path, bytes) pairs for the fresh-install stamp, or [] when there is nothing to record."""
    try:
        meta_path = os.path.join(build.REL_DIR, "release.json")
        overlay_path = os.path.join(build.REL_DIR, "skeuse-overlay.tar")
        if not (os.path.exists(meta_path) and os.path.exists(overlay_path)):
            return []
        dev = dev or devices.current()
        meta = json.load(open(meta_path))
        version = release_version or meta.get("version") or build.RELEASE
        man = build.load_final_manifest(dev, version) if dev.hw_step else None
        kind = "final"
        if man is None:
            kind = "overlay"
            if dev.hw_step:
                log("No saved final system manifest; recording the overlay's manifest instead.")
            with tarfile.open(overlay_path) as t:
                man = json.load(t.extractfile("manifest.json"))
        stamp = {
            "version": version,
            "manifest": kind,
            "device": dev.key,
            "overlay_sha256": meta.get("overlay", {}).get("sha256"),
            "kernel_sha256": meta.get("kernel", {}).get("sha256"),
            "kernel_n69u_sha256": meta.get("kernel_n69u", {}).get("sha256"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        log(f"Recorded Skeuse {stamp['version']} manifest on phone ({kind}).")
        return [("/" + RELEASE_STAMP, json.dumps(stamp, indent=1).encode()),
                ("/" + MANIFEST_STAMP, compact_manifest_bytes(man))]
    except Exception as e:
        log(f"Note: could not save release manifest on phone ({e}).")
        return []


def stamp_fresh_install(ssh, release_version, log, dev=None):
    """Best-effort: record the installed Skeuse version & root manifest after a fresh install. On a phone with a
    hardware step (6s family) that is the manifest of the final packaged tree, hardware files included."""
    for path, data in stamp_files(release_version, log, dev):
        try:
            ssh.put(path, data, 0o644)
        except Exception as e:
            log(f"Note: could not save {path} on the phone ({e}).")


# ---------------------------------------------------------------- main update flow
def update_phone(c, release_info=None):
    """Update an installed Skeuse phone in place (rootfs + kernel) without touching /var."""
    ok, why = build.can_build()
    if not ok:
        raise StepError(why)

    c.sub("prep")
    if not toolchain.libs_ready():
        toolchain.install_libs(c.log, c.cancel)
    if not c.turdus:
        c.turdus = toolchain.install_turdus(
            lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"turdus_merula  {d / 1e6:,.0f} MB"),
            c.cancel,
        )
        c.kpf_noop = toolchain.make_kpf_noop(c.turdus)

    # Resolve target release: prefer explicit release_info, else latest on GitHub, else pinned build.RELEASE
    if not release_info:
        release_info = updater.check_skeuse()
    target_ver = release_info["version"] if release_info else build.RELEASE
    target_url = release_info["url"] if release_info else None
    c.log(f"Target Skeuse release: {target_ver}")

    files = build.fetch_release(
        c.log,
        lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"Skeuse {target_ver}  {d / 1e6:,.0f} / {t / 1e6:,.0f} MB"),
        c.cancel,
        release=target_ver,
        release_url=target_url,
    )
    meta = json.load(open(os.path.join(build.REL_DIR, "release.json")))

    # Boot SSH ramdisk and mount /dev/disk0s1s1 read-write (/private/var is never mounted!)
    r = restore.Restorer(c)
    rd = ramdisk.Ramdisk(c)
    rd.boot(r)
    mounted = False
    tmp_work = tempfile.mkdtemp(prefix="skeuse-upd-work-")
    tar_path = None
    try:
        rd.connect()
        c.sub("inspect")
        c.progress(None, "Mounting the system partition...")
        rc, out = rd.run("mkdir -p /mnt1; /sbin/mount_hfs /dev/disk0s1s1 /mnt1 2>&1; [ -d /mnt1/System ] && echo MOUNTED", timeout=60)
        c.log(out.strip())
        if "MOUNTED" not in out:
            raise StepError("Could not mount the phone's system partition. Is Skeuse installed on this phone?")
        mounted = True

        # Verify this is an iOS 6 / Skeuse rootfs (not iOS 15)
        rc, sv = rd.run("cat /mnt1/System/Library/CoreServices/SystemVersion.plist 2>/dev/null", timeout=20, raw=True)
        if b"6.1.4" not in sv and b"10B350" not in sv:
            raise StepError("The connected phone does not look like Skeuse (iOS 6.1.4). Aborting so nothing is damaged.")

        # Detect board model (n69ap / n69uap; n71ap / n71map on an iPhone 6s)
        rc, model_out = rd.run("sysctl -n hw.model 2>/dev/null || device_infos 2>/dev/null || true", timeout=20)
        dev, board = None, None
        for tok in re.findall(r"[A-Za-z0-9]+", model_out or ""):
            dev, board = devices.by_model(tok)
            if dev:
                break
        if not dev:
            dev, board = devices.SE, ("n69uap" if "n69u" in (model_out or "").lower() else "n69ap")
        c.log(f"Detected board: {board}")

        # Check hacktivation state on /mnt1/usr/libexec/lockdownd
        rc, hact_bytes = rd.run(f"dd if=/mnt1{phone.LOCKDOWND} bs=1 skip={phone.HACT_OFFSET} count=2 2>/dev/null", timeout=20, raw=True)
        is_hacktivated = (hact_bytes == phone.HACT)
        c.log(f"Hacktivated: {is_hacktivated}")

        # Check for existing release & manifest stamp on the phone
        rc, old_rel_raw = rd.run(f"cat /mnt1/{RELEASE_STAMP} 2>/dev/null", timeout=20, raw=True)
        old_rel = None
        if rc == 0 and old_rel_raw:
            try:
                old_rel = json.loads(old_rel_raw.decode("utf-8", "replace"))
                c.log(f"Phone currently has Skeuse {old_rel.get('version', 'unknown')}.")
            except ValueError:
                pass

        rc, old_man_gz = rd.run(f"cat /mnt1/{MANIFEST_STAMP} 2>/dev/null", timeout=60, raw=True)
        old_man = None
        if rc == 0 and old_man_gz:
            try:
                old_man = json.loads(gzip.decompress(old_man_gz).decode("utf-8"))
            except Exception as e:
                c.log(f"Could not read saved manifest ({e}); falling back to full scan.")

        # Pull current kernelcache from phone to check if kernel changed & keep its IM4M
        rc, phone_kc_bytes = rd.run(f"cat /mnt1/{KERNEL_PATH} 2>/dev/null", timeout=120, raw=True)
        if rc != 0 or not phone_kc_bytes:
            phone_kc_bytes = None
            c.log("No existing kernelcache found on /mnt1; will install fresh.")

        # Prepare updated files & kernel on the computer
        c.sub("prepare")
        c.progress(None, "Preparing updated files...")

        # Always need iOS 10 IPSW for kernel delta check/apply
        ipsw10 = toolchain.ensure_ipsw(
            toolchain.fw("10", dev),
            lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"iOS 10.2.1  {d / 1e6:,.0f} / {t / 1e6:,.0f} MB"),
            c.cancel,
        )
        os.makedirs(build.WORK, exist_ok=True)
        kc_stock = build._ios10_parts(ipsw10, c.log, dev)
        new_kc_bytes = prepare_kernel_update(phone_kc_bytes, board, files, kc_stock, tmp_work, c.log, c.cancel)

        # The manifest to install. SE: the release overlay's manifest (bytes come from the stock images and the
        # overlay). 6s family: the packaged system tree, overlay plus the hardware step, which also supplies every
        # file's bytes. Its packaging needs the SE's 10.2.1 image and the iOS 6.1.4 one.
        stage = None
        if dev.hw_step:
            if not os.path.exists(os.path.join(build.R, "tools", dev.hw_step)):
                raise StepError(f"The {dev.short} update needs Skeuse tools newer than release {target_ver}.\n"
                                "Set SKEUSE_REPO to a Skeuse checkout that has tools/" + dev.hw_step + ".")
            c.progress(None, "Building the updated system tree...")
            ipsw10_overlay = toolchain.ensure_ipsw(
                toolchain.fw("overlay10"),
                lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"iOS 10.2.1 (iPhone SE)  {d / 1e6:,.0f} / {t / 1e6:,.0f} MB"),
                c.cancel,
            )
            ipsw6 = toolchain.ensure_ipsw(
                toolchain.IPSW6,
                lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"iOS 6.1.4  {d / 1e6:,.0f} / {t / 1e6:,.0f} MB"),
                c.cancel,
            )
            build.stage_tree(files, ipsw6, ipsw10, dev, c.log, c.cancel, ipsw10_overlay=ipsw10_overlay)
            new_man, index = build.root_tar_manifest(build.ROOT_TAR, c.log)
            stage = build.RootTar(build.ROOT_TAR, index)
        else:
            new_man, _, _ = load_overlay_manifest(files["overlay"])

        dyld_candidates = []
        if old_man is not None:
            try:
                to_write, to_delete = diff_manifests(old_man, new_man)
                c.log(f"Manifest diff: {len(to_write)} file(s) to update, {len(to_delete)} to remove.")
            except Exception as e:
                c.log(f"Could not compare with the saved manifest ({e}); falling back to full scan.")
                old_man = None
        if old_man is None:
            to_write, dyld_candidates, to_delete = fallback_diff_against_phone(rd, new_man, c.log)

        all_candidates = to_write + [d[0] for d in dyld_candidates]
        need_ios6 = stage is None and any(
            e["t"] == "f" and (e.get("how") == "same" or str(e.get("src", "")).startswith("ios6:"))
            for e in all_candidates
        )
        need_ios10_fs = stage is None and any(
            e["t"] == "f" and str(e.get("src", "")).startswith("ios10:")
            for e in all_candidates
        )

        ipsw6 = None
        if need_ios6:
            ipsw6 = toolchain.ensure_ipsw(
                toolchain.IPSW6,
                lambda d, t, r: c.progress(int(d * 100 / t) if t else None, f"iOS 6.1.4  {d / 1e6:,.0f} / {t / 1e6:,.0f} MB"),
                c.cancel,
            )
            if not os.path.exists(build.STOCK_DMG):
                build._extract_stock_rootfs(ipsw6, c.log)

        mounted6 = mounted10 = False
        try:
            if need_ios6:
                if not build.PURE:
                    build._attach(build.STOCK_DMG, build.MNT6, True, c.log)
                    mounted6 = True
                else:
                    build._unpack(build.STOCK_DMG, build.MNT6, None, c.log, c.cancel)
                    mounted6 = True
            if need_ios10_fs:
                if not build.PURE:
                    build._attach(build.IOS10_DMG, build.MNT10, False, c.log)
                    mounted10 = True
                else:
                    build._unpack(build.IOS10_DMG, build.MNT10, None, c.log, c.cancel)
                    mounted10 = True

            tar_path, large_paths, write_count = build_update_tarball(
                to_write, dyld_candidates, files["overlay"],
                build.MNT6 if need_ios6 else "", build.MNT10 if need_ios10_fs else "",
                rd, is_hacktivated, c.log, c.cancel, stage=stage,
            )
        finally:
            if not build.PURE:
                if mounted6:
                    build._detach(build.MNT6)
                if mounted10:
                    build._detach(build.MNT10)
            else:
                for flag, d in ((mounted6, build.MNT6), (mounted10, build.MNT10)):
                    if flag:
                        shutil.rmtree(d, ignore_errors=True)
                        try:
                            os.remove(d + ".done")
                        except OSError:
                            pass

        # Apply changes to /mnt1
        c.sub("apply")
        _resolve_var_links(rd, c.log)
        if write_count == 0 and not to_delete and new_kc_bytes is None:
            c.log("Everything on the phone already matches this Skeuse release.")
        else:
            # 1. Remove deleted files
            if to_delete:
                c.progress(None, f"Removing {len(to_delete)} obsolete file(s)...")
                # Delete in batches to avoid command-line length limits
                for i in range(0, len(to_delete), 100):
                    batch = " ".join(shlex.quote("/mnt1/" + p) for p in to_delete[i:i + 100])
                    rd.run(f"rm -f {batch} 2>/dev/null; true", timeout=60)

            # 2. Unlink large files about to be replaced so 96%-full / doesn't hit ENOSPC
            if large_paths:
                c.log(f"Freeing space for {len(large_paths)} large file(s)...")
                for p in large_paths:
                    rd.run(f"rm -f {shlex.quote('/mnt1/' + p)} 2>/dev/null; true", timeout=30)

            # 3. Extract updated root files
            if tar_path:
                c.log(f"Applying {write_count} updated entry/entries ({os.path.getsize(tar_path) / 1e6:.1f} MB compressed)...")
                _stream_tar_to_mnt1(rd, tar_path, c.progress, c.cancel)

            # 4. Write updated kernelcache atomically
            if new_kc_bytes is not None:
                c.log(f"Updating kernelcache ({len(new_kc_bytes) / 1e6:.1f} MB)...")
                kc_new = f"/mnt1/{KERNEL_PATH}.new"
                kc_dst = f"/mnt1/{KERNEL_PATH}"
                rd.run("mkdir -p /mnt1/System/Library/Caches/com.apple.kernelcaches", timeout=20)
                _stream_file_to_ramdisk(rd, new_kc_bytes, kc_new, c.progress, "Updating kernel...", c.cancel)
                rc, out = rd.run(
                    f"chmod 644 {shlex.quote(kc_new)} && chown 0:0 {shlex.quote(kc_new)} && "
                    f"mv -f {shlex.quote(kc_new)} {shlex.quote(kc_dst)} && echo KC_OK",
                    timeout=30,
                )
                if "KC_OK" not in out:
                    raise StepError("Could not finish installing the updated kernelcache.")

        # Always save the latest release & manifest stamps so future updates are instant
        stamp = {
            "version": target_ver,
            "board": board,
            "overlay_sha256": meta.get("overlay", {}).get("sha256"),
            "kernel_sha256": meta.get("kernel", {}).get("sha256"),
            "kernel_n69u_sha256": meta.get("kernel_n69u", {}).get("sha256"),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _stream_file_to_ramdisk(rd, json.dumps(stamp, indent=1).encode(), "/mnt1/" + RELEASE_STAMP, cancel=c.cancel)
        _stream_file_to_ramdisk(rd, compact_manifest_bytes(new_man), "/mnt1/" + MANIFEST_STAMP, cancel=c.cancel)
        rd.run(f"chmod 644 /mnt1/{RELEASE_STAMP} /mnt1/{MANIFEST_STAMP} && chown 0:0 /mnt1/{RELEASE_STAMP} /mnt1/{MANIFEST_STAMP}", timeout=20)
        if stage is not None:
            try:
                os.remove(build.ROOT_TAR)   # the larger data.tar stays: the install rebuilds /var from it
            except OSError:
                pass

        rc, out = rd.run("sync; umount /mnt2 2>/dev/null; umount /mnt1 2>&1; echo UMOUNT=$?", timeout=120)
        c.log(out.strip())
        if "UMOUNT=0" not in out:
            raise StepError("The system partition did not unmount cleanly.")
        mounted = False
        rd.fix_ios6_system()
    finally:
        if mounted:
            try:
                rd.run("sync; umount /mnt2 2>/dev/null; umount /mnt1 2>/dev/null", timeout=30)
            except Exception:
                pass
        rd.reboot()
        if tar_path:
            try:
                os.remove(tar_path)
            except OSError:
                pass
        shutil.rmtree(tmp_work, ignore_errors=True)

    dev = devices.current(c.state)
    devices.set_installed(c.state, dev, target_ver)

    # Boot the updated phone back into Skeuse if we have its boot blocks
    time.sleep(5)
    if restore.boot_files_ready(dev):
        c.sub("boot")
        r.boot(skeuse=True, reuse_blocks=True)
    else:
        c.log(f"The saved boot files for the {dev.name} are not on this computer; skipping automatic boot.")
    return target_ver
