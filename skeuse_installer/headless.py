# Skeuse Manager - build the IPSW without the GUI or a phone (used to test a release): python3 skeuse_installer.py --build-only
# SKEUSE_DEVICE=6s builds for the iPhone 6s, SKEUSE_DEVICE=6splus for the iPhone 6s Plus (default: the iPhone SE).
# SKEUSE_IOS=7 builds iOS 7.1.2 instead of iOS 6.1.4 (iPhone SE and iPhone 6s).
import os
import threading

from . import build, core, devices, toolchain


def build_only():
    cancel = threading.Event()
    log = lambda s: print(s, flush=True)

    def prog(label):
        last = [-1]

        def cb(done, total, rate):
            pct = int(done * 100 / total) if total else 0
            if pct // 10 != last[0]:
                last[0] = pct // 10
                print(f"  {label}: {pct}%  {rate / 1e6:.1f} MB/s", flush=True)
        return cb

    if not toolchain.libs_ready():
        toolchain.install_libs(log, cancel)
    dev = devices.select(devices.current())
    log(f"Building for: {dev.name}")
    ipsw10 = toolchain.ensure_ipsw(toolchain.fw("10", dev), prog("iOS 10.2.1"), cancel)
    ipsw10_overlay = ipsw10 if dev is devices.SE else toolchain.ensure_ipsw(toolchain.fw("overlay10"), prog("iOS 10.2.1 (iPhone SE)"), cancel)
    step = lambda s: print("== " + s, flush=True)
    if os.environ.get("SKEUSE_IOS") == "7":
        ipsw7 = toolchain.ensure_ipsw(toolchain.IPSW7, prog("iOS 7.1.2"), cancel)
        print("BUILT", build.build_ios7(ipsw10, ipsw7, log, step, cancel, prog("Skeuse"), ipsw10_overlay=ipsw10_overlay, dev=dev))
        return
    ipsw6 = toolchain.ensure_ipsw(toolchain.IPSW6, prog("iOS 6.1.4"), cancel)
    out = build.build(ipsw10, ipsw6, log, step, cancel, prog("Skeuse"),
                      ipsw10_overlay=ipsw10_overlay, dev=dev)
    print("BUILT", out)
