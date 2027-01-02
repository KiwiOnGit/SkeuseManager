# Skeuse Manager - the turdus_merula restore + tethered boot flow, used for iOS 15.8.8 and for Skeuse.
#   turdusra1n -D ; turdus_merula --get-shcblock IPSW ; turdusra1n -D ; turdus_merula -o --load-shcblock SHC IPSW
#   turdusra1n -g ; turdusra1n -g -i SEP.img4 -C SHC ; turdusra1n -TP PTEBLOCK
import glob
import os
import time
import re
import shutil
import subprocess

from . import core, devices
from .core import Cancelled, Proc, StepError

BOOTARGS_SKEUSE = "debug=0x14e wdt=-1 amfi_get_out_of_my_way=1 cs_enforcement_disable=1"
# Sub-steps when the one-DFU start did not work: the pteblock path needs the phone in DFU mode for each tool run.
BOOT_BLOCK_SUBS = [("blk1", "Enter DFU mode (boot key 1)"), ("blk2", "Enter DFU mode (boot key 2)"),
                   ("boot", "Start the phone")]
USB_DENIED = re.compile(r"permission denied|LIBUSB_ERROR_ACCESS|Insufficient permissions|not permitted", re.I)

UDEV_RULE = 'SUBSYSTEM=="usb", ATTR{idVendor}=="05ac", MODE="0666", TAG+="uaccess"\n'
UDEV_RULE_PATHS = (
    "/etc/udev/rules.d/39-skeuse-apple-dfu.rules",
    "/etc/udev/rules.d/99-libirecovery.rules",
)


def has_udev_rule():
    """Linux only: True if a udev rule already grants user access to Apple DFU/Recovery USB devices."""
    return any(os.path.exists(p) for p in UDEV_RULE_PATHS)


def install_udev_rule():
    """Linux only: let the current user talk to Apple devices in DFU. Shows the system's own password dialog."""
    cmd = ("printf '%s' '" + UDEV_RULE.replace("'", "") + "' > /etc/udev/rules.d/39-skeuse-apple-dfu.rules"
           " && udevadm control --reload-rules && udevadm trigger")
    if core.which("pkexec"):
        return subprocess.run(["pkexec", "sh", "-c", cmd]).returncode == 0
    return False


BOOT_DIR = os.path.join(core.DATA, "boot")


def boot_dir(dev=None):
    """Where one phone's saved boot key blocks live. Each phone has its own ECID and SEP, so the blocks are kept
    per phone: several Skeuse phones can share one computer."""
    dev = dev or devices.current()
    return os.path.join(BOOT_DIR, dev.key)


def boot_files_ready(dev=None):
    """True when the phone can be started from the saved files: a pteblock, or the files for a -T -C start."""
    d = boot_dir(dev)
    return os.path.exists(os.path.join(d, "pteblock.bin")) or bool(direct_files(d))


def direct_files(d):
    """The saved files a pteblock-less start (turdusra1n -T -C) needs, or [] if any is missing."""
    files = [os.path.join(d, n) for n in ("shcblock.bin", "signed-SEP.img4", "SEP.im4p")]
    return files if all(os.path.exists(p) for p in files) else []


def migrate_boot_files(dev=None):
    """Older versions kept one set of boot blocks in data/boot/ itself. They belong to the phone that was restored
    last, the one saved in the state; move them under data/boot/<phone>/."""
    dev = dev or devices.current()
    if not os.path.exists(os.path.join(BOOT_DIR, "pteblock.bin")) or boot_files_ready(dev):
        return
    os.makedirs(boot_dir(dev), exist_ok=True)
    for name in ("pteblock.bin", "shcblock.bin"):
        src = os.path.join(BOOT_DIR, name)
        if os.path.exists(src):
            shutil.move(src, os.path.join(boot_dir(dev), name))


class Restorer:
    def __init__(self, ctx):
        self.c = ctx  # RunContext (stages.py)
        d = ctx.turdus
        self.bin = os.path.join(d, "bin")
        self.cwd = d  # turdusra1n/turdus_merula keep blocks in ./block and ./image4

    # -------------------------------------------------------------- tool runner
    def _run(self, exe, args, watch=None, timeout=None, line_cb=None):
        cmd = [os.path.join(self.bin, exe)] + list(args)
        self.c.log("$ " + " ".join(os.path.basename(x) if i == 0 else x for i, x in enumerate(cmd)))
        p = Proc(cmd, cwd=self.cwd, on_line=line_cb or self.c.log, cancel=self.c.cancel)
        picked = {"n": False}

        def w(line):  # turdus lists the signed firmwares (the SEP source) and waits; take the first
            if not picked["n"] and re.match(r"\s*\[1\]\s", line):
                picked["n"] = True
                p.send("1\n")
            if "Process will start" in line:  # tool's own DFU helper: drop it, our wizard guides instead
                dropped["n"] = True
                p.kill()
            if watch:
                return watch(line)
        dropped = {"n": False}
        rc = p.wait(timeout=timeout, watch=w)
        if dropped["n"]:
            raise StepError("The phone dropped out of DFU mode.")
        joined = "\n".join(p.lines[-40:])
        if rc != 0 and core.IS_LINUX and USB_DENIED.search(joined):
            raise StepError("USB_PERMISSION")
        return rc, p.lines

    def _newest(self, pattern):
        files = glob.glob(os.path.join(self.cwd, pattern))
        return max(files, key=os.path.getmtime) if files else None

    # -------------------------------------------------------------- DFU
    def ensure_dfu(self, auto_device=False):
        if core.IS_LINUX and not has_udev_rule():
            raise StepError("USB_PERMISSION")
        for _ in range(12):  # the phone drops off USB for a moment between steps; give it time before asking
            if core.device_mode() in ("dfu", "pwned-dfu"):
                break
            time.sleep(0.5)
        else:
            self.c.ui.dfu_wizard()  # blocks until the device shows up in DFU or the user cancels
            if core.device_mode() not in ("dfu", "pwned-dfu"):
                raise StepError("The phone did not enter DFU mode.")
        if auto_device:
            self.use_connected()
        self.check_model()

    def use_connected(self):
        """Boot my phone: use the phone that is actually in DFU, so two Skeuse phones can share one computer."""
        got, board, _ = devices.connected()
        if got is not None and got is not devices.current(self.c.state):
            self.c.log(f"The phone in DFU mode is the {got.name} ({board}); using its saved boot files.")
            devices.select(got, self.c.state)

    def check_model(self):
        """Refuse to send one phone's firmware to another (an SE and a 6s look alike in DFU)."""
        want = devices.current(self.c.state)
        got, board, _ = devices.connected()
        if got is not None and got is not want:
            raise StepError(f"The phone in DFU mode is an {got.name} ({board}), but this run is for an {want.name}. "
                            "Nothing was sent to it.")

    def pwn(self):
        """DFU -> pwned DFU (checkm8). Retries here, without redoing earlier steps, until it works or the user stops."""
        n = 0
        while True:
            self.ensure_dfu()
            if core.device_mode() == "pwned-dfu":
                return
            rc, _ = self._run("turdusra1n", ["-D"], timeout=180)
            if rc == 0:
                return
            n += 1
            self.c.log("The exploit did not take.")
            if not self.c.ui.confirm("The phone didn't unlock",
                                     "This sometimes needs a few tries. Unplug and replug the cable if it keeps failing. "
                                     "You'll be guided into DFU mode again.", "Try again", cancel_label="Stop"):
                raise Cancelled()
            self.c.ui.dfu_wizard()

    def _retry(self, what, fn):
        """Run fn; on a StepError offer to repeat just this part."""
        while True:
            try:
                return fn()
            except StepError as e:
                if str(e) == "USB_PERMISSION" or not self.c.ui.confirm("Something went wrong", str(e), "Try again", cancel_label="Stop"):
                    raise
                self.c.log(f"Retrying: {what}")

    # -------------------------------------------------------------- restore
    def restore(self, ipsw, label, final=False):
        c = self.c
        c.sub("dfu1")
        self.pwn()
        c.sub("keys")

        def get_block():
            self.pwn()  # no-op while still in pwned DFU; re-enters DFU after a failed try
            for f in glob.glob(os.path.join(self.cwd, "block/*restore-shcblock*")):
                os.remove(f)  # stale blocks from an earlier IPSW (e.g. 10.3.3) would hide a failed run
            hint = "If this stays at 100% for more than ~15 seconds, unplug and replug the cable."
            c.ui.set_progress(None, f"Reading security keys... {hint}")

            def watch_keys(line):
                if "Uploading" in line and "%" in line or core.BAR_PART.match(line):
                    bar = core.bar_line(line)
                    pct = int(bar[1]) if bar else None
                    if pct is not None:
                        c.ui.set_progress(pct, hint if pct >= 100 else f"Reading security keys ({pct}%)... {hint}")
                        c.tool(pct, "Uploading")

            rc, _ = self._run("turdus_merula", ["--get-shcblock", ipsw], watch=watch_keys, timeout=900)
            c.tool(None, "")
            shc = self._newest("block/*restore-shcblock*")
            if rc != 0 or not shc:
                raise StepError("Could not read the SEP key block from the phone.")
            return shc
        shc = self._retry("key block", get_block)
        c.log(f"shcblock: {os.path.basename(shc)}")
        c.sub("dfu2")
        self.pwn()
        c.sub("restore")
        sent = {"yes": False}
        picked2 = {"n": False}
        stage = {"n": 0, "pct": 0, "what": ""}

        def show(pct, text, tool=None, label=""):
            """pct: how far the restore is overall (0-100, the restore sub-step). tool/label: the tool's own bar."""
            stage["pct"] = max(stage["pct"], min(100, int(pct)))
            c.progress(stage["pct"], text)
            if tool is not None:
                c.tool(tool, label)

        # idevicerestore_fork's progress: stage 0 checks the phone, 1 sends the NOR data, 2 sends the filesystem,
        # 3 verifies it, 4 flashes the firmware and 7 is DONE. Each part runs 0.0 to 1.0, except 4 and 7 (just 1.0).
        SPAN = {0: (0, 3), 1: (3, 28), 2: (28, 62), 3: (62, 82), 4: (82, 96), 7: (100, 100)}
        WHAT = {0: "Preparing the phone for the restore...", 1: "Preparing the phone for the restore...",
                2: "Writing the system to the phone...", 3: "Verifying the restore..."}

        def stage_pct(n, part):
            a, b = SPAN.get(n, SPAN[4])
            return a + (b - a) * min(max(part, 0.0), 1.0)

        def watch(line):
            m = core.RESTORE_PROGRESS.match(line)
            if m:
                n, part = int(m.group(1)), float(m.group(2))
                stage["n"], stage["part"] = n, part
                label = "Uploading" if n in (1, 2) else "Verifying" if n == 3 else "Installing"
                show(stage_pct(n, part), WHAT.get(n, "Installing the firmware..."), stage_pct(n, part), label)
            # An upload within a stage: "Uploading:   0.4" or "Uploading [===  ]  40.0%" (a part, 0.0 to 1.0).
            m = core.BAR_PART.match(line) or core.BAR_LINE.match(line)
            if m:
                part = float(m.group(2)) / (1 if m.re is core.BAR_PART else 100)
                n = stage["n"]
                pct = stage_pct(n, part) if n in (1, 2) else stage["pct"]
                show(stage["pct"], WHAT.get(n, f"Uploading {stage['what'] or 'file'}..."), pct, "Uploading")
            if line.startswith("Sending ") and line.endswith("..."):
                stage["what"] = line[len("Sending "):-3].split(" (")[0]
            if not picked2["n"] and re.match(r"\s*\[1\]\s", line):
                picked2["n"] = True
                proc.send("1\n")
            if not sent["yes"] and "YES" in line and re.search(r"type|enter|confirm|continue", line, re.I):
                sent["yes"] = True
                proc.send("YES\n")

        cmd = [os.path.join(self.bin, "turdus_merula"), "-o", "-P", "--load-shcblock", shc, ipsw]
        c.log("$ turdus_merula -o -P --load-shcblock <block> <ipsw>")
        def log_line(s):   # progress lines move the bar; they do not need a line of their own
            if not (core.RESTORE_PROGRESS.match(s) or core.BAR_PART.match(s) or core.BAR_TEXT.match(s) or core.BAR_LINE.match(s)):
                c.log(s)
        proc = Proc(cmd, cwd=self.cwd, on_line=log_line, cancel=c.cancel)
        rc = proc.wait(timeout=7200, watch=watch)
        text = "\n".join(proc.lines[-60:])
        if rc != 0:
            if core.IS_LINUX and USB_DENIED.search(text):
                raise StepError("USB_PERMISSION")
            raise StepError("The restore did not finish.\n" + "\n".join(proc.lines[-4:]))
        c.progress(100)
        c.tool(None, "")

    # -------------------------------------------------------------- boot blocks + tethered boot
    def _sep_img4(self, required=True):
        dev = devices.current(self.c.state)
        f = self._newest("image4/*-" + dev.product_type + "-signed-SEP.img4") or self._newest("image4/*signed-SEP.img4")
        if not f and required:
            raise StepError("The restore did not leave the SEP file needed to boot. Run the restore again.")
        return f

    def _sep_im4p(self):
        """The SEP firmware (im4p) the restore unpacked, for the -T -C boot that needs no pteblock."""
        dev = devices.current(self.c.state)
        return (self._newest("image4/*-" + dev.product_type + "-*-SEP.im4p") or self._newest("image4/*-SEP.im4p"))

    def save_direct_files(self, dev, shc, img4, im4p):
        """Keep the files a pteblock-less start (turdusra1n -T -C) needs, so 'Boot my phone' can use it too."""
        d = boot_dir(dev)
        os.makedirs(d, exist_ok=True)
        for src, name in ((shc, "shcblock.bin"), (img4, "signed-SEP.img4"), (im4p, "SEP.im4p")):
            shutil.copy2(src, os.path.join(d, name))
        # Also keep a pteblock from this same phone if there is one, so the -TP fallback works too.
        key = f"{os.path.basename(shc).split('-')[0]}-{dev.product_type}"
        ptes = sorted(glob.glob(os.path.join(self.cwd, "block", key + "-*pteblock*")), key=os.path.getmtime)
        if ptes:
            shutil.copy2(ptes[-1], os.path.join(d, "pteblock.bin"))

    def _boot_direct(self, skeuse, dev, saved=False):
        """Try starting straight from the restore's own files, without reading a pteblock (one DFU instead of three):
        turdusra1n -T -C <shcblock> -i <signed-SEP.img4> -p <SEP.im4p>. The shcblock the restore's 'keys' step saved
        is the same block 'turdusra1n -g' would read. Returns True if the phone started; False to use -TP instead."""
        c = self.c
        if saved:
            files = direct_files(boot_dir(dev))
            if not files:
                return False
            shc, img4, im4p = files
        else:
            shc = self._newest(f"block/*-{dev.product_type}-*restore-shcblock*")
            img4 = self._sep_img4(required=False)
            m = re.search(r"-(\d+\.\d+(?:\.\d+)?)-restore-shcblock", os.path.basename(shc or ""))
            im4p = self._newest(f"image4/*-{dev.product_type}-{m.group(1)}-SEP.im4p") if m else None
            im4p = im4p or self._sep_im4p()
            if not (shc and img4 and im4p):
                c.log("The restore did not leave the files for a pteblock-less start.")
                return False
        args = ["-T", "-C", shc, "-i", img4, "-p", im4p]
        if skeuse:
            args += ["-K", c.kpf_noop, "-e", BOOTARGS_SKEUSE + " -v"]
        self.ensure_dfu()
        try:
            rc, _ = self._run("turdusra1n", args, timeout=300)
        except StepError as e:
            if str(e) == "USB_PERMISSION":
                raise
            c.log(f"Starting without a pteblock failed ({e}).")
            return False
        if rc == 0:
            c.log("Started the phone without a pteblock (one DFU).")
            if not saved:
                self.save_direct_files(dev, shc, img4, im4p)
            return True
        c.log("Starting without a pteblock did not work; reading the boot key blocks instead.")
        return False

    def save_boot_files(self, dev=None):
        """Keep the boot key blocks for 'Boot my phone'; the phone needs them after every power-off."""
        dev = dev or devices.current(self.c.state)
        d = boot_dir(dev)
        os.makedirs(d, exist_ok=True)
        for pat, name in (("block/*current-pteblock*", "pteblock.bin"), ("block/*current-shcblock*", "shcblock.bin")):
            f = self._newest(pat)
            if f:
                shutil.copy2(f, os.path.join(d, name))
        # The restore's SEP files too, so 'Boot my phone' can try the one-DFU start (turdusra1n -T -C) first.
        img4, im4p = self._sep_img4(required=False), self._sep_im4p()
        if img4 and im4p:
            shutil.copy2(img4, os.path.join(d, "signed-SEP.img4"))
            shutil.copy2(im4p, os.path.join(d, "SEP.im4p"))

    def boot(self, skeuse=False, reuse_blocks=False, auto_device=False):
        c = self.c
        if auto_device:
            self.ensure_dfu(auto_device=True)  # waits for / guides into DFU, then picks the phone in DFU
        dev = devices.current(c.state)
        if reuse_blocks and not boot_files_ready(dev):
            # No saved boot files for this phone (e.g. a phone installed before they were kept per phone):
            # read the boot key blocks now and save them, as an install's last step does.
            c.log(f"No saved boot files for the {dev.name}; reading the boot key blocks from the phone.")
            reuse_blocks = False
        if not reuse_blocks:
            c.sub("blocks")
        else:
            c.sub("boot")
        if self._boot_direct(skeuse, dev, saved=reuse_blocks):
            return  # started with a single DFU; nothing else to read
        if not reuse_blocks:
            # The pteblock path needs the phone in DFU mode for each tool run: list each one.
            prefix = [x for x in c._sub_items if x[0] not in ("blocks", "boot")]
            c.subs(prefix + BOOT_BLOCK_SUBS, "blk1")

            def blocks1():
                self.ensure_dfu()
                for f in glob.glob(os.path.join(self.cwd, "block/*current-shcblock*")):
                    os.remove(f)  # stale ones would hide a failed run
                rc, _ = self._run("turdusra1n", ["-g"], timeout=300)
                shc = self._newest("block/*current-shcblock*")
                if rc != 0 or not shc:
                    raise StepError("Could not read the boot key block (step 1 of 2).")
                return shc
            shc = self._retry("boot block 1", blocks1)
            c.sub("blk2")

            def blocks2():
                self.ensure_dfu()
                for f in glob.glob(os.path.join(self.cwd, "block/*current-pteblock*")):
                    os.remove(f)  # stale ones would hide a failed run
                self._run("turdusra1n", ["-g", "-i", self._sep_img4(), "-C", shc], timeout=300)
                if not self._newest("block/*current-pteblock*"):
                    raise StepError("Could not read the boot key block (step 2 of 2).")
            self._retry("boot block 2", blocks2)
            self.save_boot_files(dev)
        pte = os.path.join(boot_dir(dev), "pteblock.bin") if reuse_blocks else self._newest("block/*current-pteblock*")
        if not pte or not os.path.exists(pte):
            raise StepError(f"The saved boot files for the {dev.name} are missing. Run the install once so they are saved.")
        c.sub("boot")

        def go():
            self.ensure_dfu()
            args = ["-TP", pte]
            if skeuse:
                # Never pass -V alongside -e: turdusra1n does snprintf(buf, 0x100, "%s -v", buf) (UB),
                # which on Linux glibc wipes buf to " -v" and drops all extra boot args (#15).
                args += ["-K", c.kpf_noop, "-e", BOOTARGS_SKEUSE + " -v"]
            rc, lines = self._run("turdusra1n", args, timeout=300)
            if rc != 0:
                raise StepError("The phone did not start. Unplug it, then try this step again.\n" + "\n".join(lines[-3:]))
        self._retry("tethered boot", go)
