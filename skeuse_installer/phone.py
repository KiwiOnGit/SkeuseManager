# Skeuse Manager - talking to the phone once it is up: activation capture (iOS 15.8.8) and SSH (iOS 6).
# Uses pymobiledevice3 for usbmuxd, so it works wherever usbmuxd runs (built in on macOS; package "usbmuxd" on Linux).
import asyncio
import os
import plistlib
import re
import socket
import subprocess
import time

from . import core
from .core import StepError

DEFAULT_SSH_PASSWORD = "alpine"
USBMUXD_HINT = ("Could not talk to the phone over USB. On Linux this needs the 'usbmuxd' service "
                "(try 'sudo systemctl start usbmuxd' or 'sudo usbmuxd -p -f', then replug the cable).")


def _usbmuxd_alive():
    sock_path = "/var/run/usbmuxd"
    if not os.path.exists(sock_path):
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(sock_path)
        return True
    except OSError:
        return False
    finally:
        s.close()


def ensure_usbmuxd(log=None, interactive=True):
    """Linux only: ensure usbmuxd is running (Legacy iOS Kit stops it when the SSH ramdisk exits)."""
    if not core.IS_LINUX or _usbmuxd_alive():
        return True
    if log:
        log("usbmuxd is not running; attempting to start it...")
    # a dead socket left by a killed usbmuxd ("Transport endpoint is not connected") blocks a fresh start
    start_cmd = "rm -f /var/run/usbmuxd; systemctl restart usbmuxd 2>/dev/null || usbmuxd"
    attempts = [["sudo", "-n", "sh", "-c", start_cmd]]
    if interactive and core.which("pkexec"):
        attempts.append(["pkexec", "sh", "-c", start_cmd])
    for cmd in attempts:
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except Exception:
            continue
        for _ in range(10):
            if _usbmuxd_alive():
                if log:
                    log("usbmuxd is running.")
                return True
            time.sleep(0.3)
    if log:
        log("Could not start usbmuxd automatically.")
    return False


def _run(coro):
    return asyncio.run(coro)


def _legacy_rsa():
    """iOS 6 sshd only offers ssh-rsa (SHA-1), which current paramiko dropped: add it back, host-key verify only."""
    import paramiko
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.exceptions import InvalidSignature
    T = paramiko.Transport
    if "ssh-rsa" in T._preferred_keys:
        return

    class LegacyRSA(paramiko.RSAKey):
        def verify_ssh_sig(self, data, msg):
            if msg.get_text() != "ssh-rsa":
                return super().verify_ssh_sig(data, msg)
            sign = msg.get_binary()
            sign = b"\x00" * max(0, (self.key.key_size + 7) // 8 - len(sign)) + sign
            try:
                self.key.public_key().verify(sign, data, padding.PKCS1v15(), hashes.SHA1()) if hasattr(self.key, "public_key") \
                    else self.key.verify(sign, data, padding.PKCS1v15(), hashes.SHA1())
                return True
            except InvalidSignature:
                return False
    T._preferred_keys = tuple(T._preferred_keys) + ("ssh-rsa",)
    T._key_info = dict(T._key_info, **{"ssh-rsa": LegacyRSA})


def apply_enhancements(ssh, prefs, log):
    """Write /private/var/mobile/Library/Preferences/com.skeuse.enhancements.plist with the user's enhancement toggles."""
    if not prefs:
        return
    import plistlib
    clean = {str(k): bool(v) for k, v in prefs.items()}
    data = plistlib.dumps(clean, fmt=plistlib.FMT_BINARY)
    path = "/private/var/mobile/Library/Preferences/com.skeuse.enhancements.plist"
    ssh.run("mkdir -p /private/var/mobile/Library/Preferences && cat > " + path +
            " && chown 501:501 " + path + " && chmod 644 " + path, stdin=data)
    disabled = [k for k, v in clean.items() if not v]
    log("Enhancement preferences written" + (f" (disabled: {', '.join(disabled)})" if disabled else " (all enabled)") + ".")


# =============================================================== SSH to iOS 6
class Ssh:
    def __init__(self, password=DEFAULT_SSH_PASSWORD, user="root"):
        self.password, self.user = password, user
        self.c = None
        self._connect_to = None

    def connect(self, cancel, timeout=300, log=None):
        import logging
        import paramiko
        from pymobiledevice3 import usbmux
        logging.getLogger("paramiko").setLevel(logging.CRITICAL)
        _legacy_rsa()
        ensure_usbmuxd(log, interactive=True)
        self._connect_to = (cancel, timeout, log)  # run() uses these to reconnect after the phone drops the session
        t0 = time.time()
        last = None
        last_logged = None
        retried_mux = False
        while time.time() - t0 < timeout:
            if cancel.is_set():
                raise core.Cancelled()
            try:
                devs = _run(usbmux.list_devices())
                if devs:
                    sock = _run(devs[0].connect(22))
                    sock.settimeout(20)
                    tr = paramiko.Transport(sock)
                    tr.banner_timeout = 20
                    tr.start_client(timeout=20)
                    tr.auth_password(self.user, self.password)
                    self.c = tr
                    return self
            except paramiko.AuthenticationException:
                raise StepError("The phone refused the SSH password.")
            except Exception as e:
                last = e
                msg = f"{type(e).__name__}: {e}"
                if log and msg != last_logged:
                    log(f"Waiting for SSH over USB ({msg})...")
                    last_logged = msg
                if core.IS_LINUX and not retried_mux and not _usbmuxd_alive():
                    retried_mux = True
                    ensure_usbmuxd(log, interactive=True)
            time.sleep(3)
        raise StepError(f"Could not reach the phone over SSH ({last}). " + USBMUXD_HINT)

    def run(self, cmd, stdin=None, timeout=60, raw=False):
        try:
            return self._run(cmd, stdin, timeout, raw)
        except Exception:
            # The phone drops an idle SSH session (e.g. while a dialog waits for the user). Reconnect once and
            # repeat the command; if the session is still up, the command itself failed and the error is real.
            if self.c is not None and self.c.is_active() or not getattr(self, "_connect_to", None):
                raise
            cancel, _, log = self._connect_to
            if log:
                log("The SSH connection to the phone was lost; reconnecting...")
            self.close()
            self.c = None
            self.connect(cancel, timeout=120, log=log)
            return self._run(cmd, stdin, timeout, raw)

    def _run(self, cmd, stdin=None, timeout=60, raw=False):
        ch = self.c.open_session()
        ch.settimeout(timeout)
        ch.exec_command(cmd)
        if stdin is not None:
            ch.sendall(stdin)
            ch.shutdown_write()
        out = b""
        while True:
            d = ch.recv(65536)
            if not d:
                break
            out += d
        rc = ch.recv_exit_status()
        return rc, (out if raw else out.decode("utf-8", "replace"))

    def put(self, remote, data, mode=0o644, owner="root:wheel"):
        rc, out = self.run(f"cat > '{remote}.new'", stdin=data)
        if rc:
            raise StepError(f"Could not write {remote}: {out.strip()}")
        rc, out = self.run(f"chmod {mode:o} '{remote}.new' && chown {owner} '{remote}.new' && mv -f '{remote}.new' '{remote}'")
        if rc:
            raise StepError(f"Could not finish writing {remote}: {out.strip()}")

    def get(self, remote):
        rc, out = self.run(f"cat '{remote}'", raw=True)
        return out if rc == 0 else None

    def set_password(self, user, new):
        """Run the phone's own passwd on a pty (it writes the password database itself)."""
        ch = self.c.open_session()
        ch.get_pty()
        ch.settimeout(15)
        ch.exec_command(f"passwd {user}")
        buf = ""
        sent = 0
        t0 = time.time()
        while time.time() - t0 < 25:
            try:
                d = ch.recv(4096)
            except Exception:
                break
            if not d:
                break
            buf += d.decode("utf-8", "replace")
            if buf.rstrip().lower().endswith("password:") and sent < 2:
                ch.send(new + "\n")
                sent += 1
                buf = ""
        rc = ch.recv_exit_status()
        if rc != 0 or sent < 2:
            raise StepError("The phone would not change the password.")

    def close(self):
        try:
            if self.c:
                self.c.close()
        except Exception:
            pass


CC10 = "/System/Library/LaunchDaemons/com.skeuse.commcenter10.plist"


CCL = "/System/Library/LaunchDaemons/com.apple.CommCenterLite.plist"


def park_commcenter(ssh, log=None):
    """The iOS 10 CommCenter crashes on every boot and SpringBoard then blocks in CoreTelephony.
    Swap in the modem-less CommCenterLite: Setup needs a CommCenter, activation does not need the modem."""
    rc, out = ssh.run(
        f"[ -f {CC10} ] && {{ launchctl unload {CC10}; mv -f {CC10} {CC10}.off; echo parked; }}; "
        f"[ -f {CCL} ] || {{ cp /.skeuse_backup/disabled_daemons/com.apple.CommCenterLite.plist {CCL} && echo lite; }}; "
        f"[ -f {CC10}.off ] && launchctl load {CCL} 2>/dev/null; sync")
    if log and ("parked" in out or "lite" in out):
        log("Cellular daemon swapped for the modem-less one.")


def install_records(ssh, found, log):
    """Put the phone's own activation files where iOS 6 reads them."""
    lk = "/var/root/Library/Lockdown"
    fp = "/var/mobile/Library/FairPlay/iTunes_Control/iTunes"
    ssh.run(f"mkdir -p {lk}/activation_records {fp} && chown root:wheel {lk} {lk}/activation_records && "
            f"chown -R mobile:mobile /var/mobile/Library/FairPlay")
    ssh.run(f"chflags -R noschg {lk}/activation_records {lk}/device_private_key.pem 2>/dev/null; true")
    ssh.put(fp + "/IC-Info.sisv", open(found["ic_info"], "rb").read(), 0o644, "mobile:mobile")
    log("IC-Info.sisv installed.")
    if found.get("activation_record"):
        ssh.put(lk + "/activation_records/activation_record.plist", open(found["activation_record"], "rb").read())
        log("Activation record installed.")
    for key, mode in (("device_private_key", 0o600), ("device_public_key", 0o644)):
        if found.get(key):
            ssh.put(lk + "/" + key + ".pem", open(found[key], "rb").read(), mode)
            log(f"{key}.pem installed.")
    ark_src = found.get("mad_ark") or found.get("data_ark")
    if ark_src:  # the captured ark carries the IMEI and the device key pair; captured values win
        try:
            new = plistlib.load(open(ark_src, "rb"))
            cur = ssh.get(lk + "/data_ark.plist")
            ark = plistlib.loads(cur) if cur else {}
            ark.update(new)
            ssh.put(lk + "/data_ark.plist", plistlib.dumps(ark, fmt=plistlib.FMT_XML))
            log("data_ark.plist merged.")
        except Exception:
            pass
    if found.get("commcenter"):
        ssh.run("mkdir -p /var/wireless/Library/Preferences")
        ssh.put("/var/wireless/Library/Preferences/com.apple.commcenter.device_specific_nobackup.plist",
                open(found["commcenter"], "rb").read(), 0o600, "25:25")  # _wireless
        log("Baseband identity installed.")
    if found.get("factorydata"):
        import io, tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            t.add(found["factorydata"], arcname="com.apple.factorydata")
        ssh.run("mount -uw / 2>/dev/null; rm -rf /System/Library/Caches/com.apple.factorydata")
        rc, out = ssh.run("tar -xf - -C /System/Library/Caches", stdin=buf.getvalue())
        log("Factory data installed." if rc == 0 else "Factory data not installed: " + out.strip())
    # lock the files in place (as A9-Activator does) so nothing rewrites them; best effort
    ssh.run(f"chflags -R schg {lk}/activation_records {lk}/device_private_key.pem 2>/dev/null; true")
    ssh.run("sync; killall lockdownd")


SSH_PLISTS = ("/Library/LaunchDaemons/com.openssh.sshd.plist", "/System/Library/LaunchDaemons/com.openssh.sshd.plist")


def disable_ssh(ssh):
    """Turn the SSH server off for good (survives reboots)."""
    for p in SSH_PLISTS:
        try:
            ssh.run(f"[ -f {p} ] && launchctl unload -w {p}")
        except Exception:  # unloading sshd can cut our own connection
            pass


LOCKDOWND = "/usr/libexec/lockdownd"
LOCKDOWN_SHIM = "/usr/lib/libSkeuSELockdownShim.dylib"
HACT_OFFSET, STOCK, HACT = 0x1AEAE, b"\x02\x46", b"\x01\x22"


def hacktivate(ssh, log):
    """Force lockdownd's should_hactivate (2 bytes); the original is kept as lockdownd.orig.
    Current images do this in-OS via libSkeuSELockdownShim, so the binary patch is skipped there."""
    rc, _ = ssh.run(f"[ -f {LOCKDOWN_SHIM} ]")
    if rc == 0:
        log("Activation is handled by the image (lockdownd shim).")
        return
    rc, cur = ssh.run(f"dd if={LOCKDOWND} bs=1 skip={HACT_OFFSET} count=2 2>/dev/null", raw=True)
    if cur == HACT:
        log("Already hacktivated.")
        return
    if rc != 0 or len(cur) != 2:
        log(f"hacktivate: read {LOCKDOWND}@{HACT_OFFSET:#x} failed (rc={rc}, got={cur.hex()!r})")
        raise StepError(f"Could not read lockdownd over SSH (rc={rc}, got {len(cur)} bytes). Try again.")
    if cur != STOCK:
        log(f"hacktivate: unexpected bytes at {LOCKDOWND}@{HACT_OFFSET:#x}: {cur.hex()} (expected {STOCK.hex()})")
        log("hacktivate: skipped; lockdownd is not the stock build, so it was left untouched.")
        return
    ssh.run(f"[ -f {LOCKDOWND}.orig ] || cp {LOCKDOWND} {LOCKDOWND}.orig")
    rc, out = ssh.run(f"printf '\\001\\042' | dd of={LOCKDOWND} bs=1 seek={HACT_OFFSET} conv=notrunc 2>&1")
    rc, new = ssh.run(f"dd if={LOCKDOWND} bs=1 skip={HACT_OFFSET} count=2 2>/dev/null", raw=True)
    if new != HACT:
        raise StepError("Could not patch lockdownd on the phone.")
    # re-sign ad hoc with its own entitlements when the phone has ldid
    ssh.run(f"which ldid >/dev/null && ldid -e {LOCKDOWND} > /tmp/ld.ent && ldid -S/tmp/ld.ent {LOCKDOWND}")
    ssh.run("sync; killall lockdownd")
    log("Hacktivation applied.")


# Veteris (App Store workaround), fetched from its author's repo at install time.
# AppSync Unified, MobileSubstrate and PreferenceLoader are already part of the Skeuse image.
VETERIS_REPO = "http://repo.victorlobe.me/"
VETERIS_PACKAGES = ("com.victorlobe.veterishelper", "com.victorlobe.veteris")  # helper first


def _deb_version(v):
    return tuple(int(n) for n in re.findall(r"\d+", v))


def _latest_veteris_debs():
    try:
        index = core.http_get(VETERIS_REPO + "Packages").decode("utf-8", "replace")
    except Exception as e:
        raise StepError(f"Could not read the Veteris repo ({e}). Check your internet connection and try again.")
    best = {}
    for block in index.split("\n\n"):
        f = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l and not l[:1].isspace())
        name = f.get("Package")
        if name in VETERIS_PACKAGES and "Filename" in f and "SHA256" in f:
            if name not in best or _deb_version(f.get("Version", "")) > _deb_version(best[name].get("Version", "")):
                best[name] = f
    missing = [n for n in VETERIS_PACKAGES if n not in best]
    if missing:
        raise StepError("The Veteris repo does not list " + ", ".join(missing) + ".")
    return [(best[n]["Filename"].removeprefix("./"), best[n]["SHA256"]) for n in VETERIS_PACKAGES]


def fetch_veteris(progress=None, cancel=None):
    d = os.path.join(core.DATA, "apps")
    os.makedirs(d, exist_ok=True)
    return [core.download(VETERIS_REPO + path, os.path.join(d, os.path.basename(path)), "sha256", h, progress, cancel)
            for path, h in _latest_veteris_debs()]


def _pkg_installed(ssh, pkg):
    rc, out = ssh.run(f"dpkg -s {pkg} 2>/dev/null | grep -c '^Status: install ok installed'")
    return rc == 0 and out.strip() == "1"


def wait_for_firmware(ssh, log=None, timeout=120, cancel=None):
    """Cydia's first-start job (com.saurik.Cydia.Startup -> /usr/libexec/cydia/firmware.sh) adds the virtual
    'firmware' package that Veteris depends on. Right after a fresh install SSH answers before that job has
    finished (it waits for GraphicsServices), so wait for the package; if the job is not doing it, run Cydia's
    firmware step ourselves. True when the package is there."""
    t0 = time.time()
    ran = False
    while True:
        if _pkg_installed(ssh, "firmware"):
            return True
        if cancel is not None and cancel.is_set():
            raise core.Cancelled()
        if time.time() - t0 >= timeout:
            return False
        if not ran and time.time() - t0 >= 40:
            ran = True
            if log:
                log("Cydia has not added the firmware package yet; running its firmware step.")
            try:
                ssh.run("/usr/libexec/cydia/firmware.sh >/tmp/cydia-firmware.log 2>&1; echo rc=$?", timeout=120)
            except Exception as e:
                if log:
                    log(f"The firmware step did not finish ({e}).")
        time.sleep(3)


def install_veteris(ssh, debs, log, cancel=None):
    """Helper first (Veteris depends on it), then Veteris; AppSync must be present or installs fail."""
    if not _pkg_installed(ssh, "ai.akemi.appsyncunified"):
        raise StepError("AppSync Unified is missing from the phone, so Veteris cannot install apps.")
    if not wait_for_firmware(ssh, log, cancel=cancel):
        raise StepError("Cydia's first-start setup has not finished on the phone yet: the 'firmware' package "
                        "Veteris depends on is not there. Wait a minute and run the install again from 'Finish up'.")
    remote = []
    for path in debs:
        r = "/var/root/" + os.path.basename(path)
        with open(path, "rb") as f:
            ssh.put(r, f.read())
        remote.append(r)
    rc, out = ssh.run("dpkg -i " + " ".join(f"'{r}'" for r in remote) + " 2>&1", timeout=300)
    ssh.run("rm -f " + " ".join(f"'{r}'" for r in remote))
    if rc:
        raise StepError("Could not install Veteris on the phone.\n" + out.strip()[-300:])
    ssh.run("su mobile -c uicache 2>&1 || uicache 2>&1", timeout=120)
    log("Veteris installed.")
