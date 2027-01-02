#!/usr/bin/env python3
# Skeuse Manager - GPL-2.0-or-later, see LICENSE.
"""iPhone 6s (N71AP / N71mAP) hardware step for a staged iOS 7.1.2 + Skeuse rootfs. Runs on an N71AP (see README.md).

  port_rootfs.py --tools SKEUSE/tools --stage DIR --ios10 DIR --owners owners.json

The iOS 7 overlay is made for the iPhone SE. The iOS 6 step (Skeuse's tools/port_rootfs_6s.py) can't be used as it is: its
patch offsets, artwork and Substrate tweaks are iOS 6's. This takes the parts that don't depend on the iOS version from it
(audio/tuning aliases, touch, Wi-Fi and Bluetooth firmware) and adds what iOS 7 needs:

  - identity: MobileGestalt's board table has the SE's two product-ids (put there by patch_dyld_cache7.py); write the 6s's
    (the /product/product-id of the two 10.2.1 DeviceTrees) over them. An id that is not in the table is an unknown device.
  - display: iOS 7.1.2 has no 375x667pt screen. IOMobileFramebufferGetDisplaySize answers 640x1136 to every process (apps ask
    through MobileGestalt, so backboardd alone is not enough) and skeuse_zoom7.dylib scales that to the panel in backboardd.
  - GPU: OpenGLES loads GLEngin1.bundle from its own folder. Skeuse's iOS 6 overlay has a link there, the v1.3.1 iOS 7 overlay
    does not; without it there is no GL context and SpringBoard crashes in CoreImage (seen on an N71AP).
    Metal's headers and the driver's shaders are missing there too (GPU_FILES): SpringBoard aborts in getClearShaderFragmentFunction.
    skeuse_align7.dylib copies pictures that don't start on 16 bytes, which the A9 driver refuses by aborting backboardd.
  - vibration: iOS 7 looks for a "vibrator" device; the 6s has the Taptic Engine on an audio amplifier. skeuse_vibe7.dylib in
    mediaserverd plays the patterns there; MobileGestalt says the phone can vibrate.
  - battery level: iOS 7's reader (AppleHDQGasGauge.plugin) drives the gauge chip through a serial port and times out on the
    iOS 10 kernel, so the phone shows 100% until it turns off. The skeuse_batt7 daemon asks the kernel instead, as iOS 10 does.
    The two must not run together, so the plug-in is removed.
  - battery drain: sandboxd can't start on the iOS 10 kernel and is restarted every 10 seconds. Skeuse's prepare_se_rootfs_7.sh turns
    it off, the v1.3.1 overlay still has it.
  - camera: Skeuse's iOS 6 plug-in with h6isp_ios7_6s.patch (normal video mode, no 180 degree turn of the rear camera).

CoreLocation, CoreMotion, locationd and VirtualAudio need nothing here: on iOS 7 they are patched to answer iPhone 5 on any board."""
import argparse
import os
import plistlib
import re
import shutil
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DSC = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_armv7s"
BACKBOARDD = "System/Library/LaunchDaemons/com.apple.backboardd.plist"
SANDBOXD = "System/Library/LaunchDaemons/com.apple.sandboxd.plist"
CAMERA = "System/Library/MediaCapture/H6ISP.mediacapture"
ZOOM = "usr/lib/skeuse_zoom7.dylib"
ALIGN = "usr/lib/skeuse_align7.dylib"
VIBE = "usr/lib/skeuse_vibe7.dylib"
BATT = "usr/libexec/skeuse_batt7"
BATT_JOB = "System/Library/LaunchDaemons/com.skeuse.batt7.plist"
GAUGE_PLUGIN = "System/Library/UserEventPlugins/AppleHDQGasGauge.plugin"
MEDIASERVERD = "System/Library/LaunchDaemons/com.apple.mediaserverd.plist"
# parts of iOS 10's GPU software that Skeuse's iOS 6 overlay installs and the v1.3.1 iOS 7 overlay leaves out: (folder, path pattern)
GPU_FILES = [
    ("System/Library/PrivateFrameworks/GPUCompiler.framework/Versions", r".*"),      # Metal's headers: shaders built from source need them
    ("System/Library/Extensions/AGXMetalA9.bundle", r"[0-9]_[0-9]\.bin|.*\.plist"),   # the driver's own shaders
    ("System/Library/Frameworks/Metal.framework", r"Info\.plist"),
    ("System/Library/PrivateFrameworks/IOAccelerator.framework", r"Info\.plist"),
]
GLENGINE = ("System/Library/Frameworks/OpenGLES.framework/GLEngin1.bundle", "/System/Library/Frameworks/OpenGLE1.framework/GLEngin1.bundle")

# (file offset in the 11D257 cache, bytes there now, new bytes, what)
CACHE_SITES = [
    (0xb393a80, "62374b79ab4ea32a2153b8702c4d05e76efe643e", "58d9c8f15fe9815df57e1e03ee6c1c54214bcbe2", "MobileGestalt: N69AP -> N71AP"),
    (0xb393aa4, "bd44635a8f05ab73f759d0531caff9e88fbcbff4", "cf6ae0d725548493801a64450abffb4626a6dc34", "MobileGestalt: N69uAP -> N71mAP"),
    # movs r2,#0; movt r2,#0x4420 (640.0f); movs r3,#0; movt r3,#0x448e (1136.0f); strd r2,r3,[r1]; movs r0,#0; bx lr; nop; nop
    (0x6779120, "00281cbfd0f8bc21002a04d140f2c220cef2000070471047",
     "0022c4f220420023c4f28e43c1e900230020704700bf00bf", "IOMobileFramebufferGetDisplaySize -> 640x1136"),
    # movs r0,#1; bx lr (it looks for a "vibrator" device; without it Settings has no vibration options)
    (0xb386428, "80b54af2", "01207047", "MobileGestalt: vibrator capability"),
]


def patch_cache(path):
    """All sites are checked before the first one is written."""
    todo = []
    with open(path, "r+b") as f:
        for off, old, new, what in CACHE_SITES:
            f.seek(off)
            cur = f.read(len(old) // 2).hex()
            if cur == new:
                print(f"cache: already {what}")
            elif cur == old:
                todo.append((off, new, what))
            else:
                sys.exit(f"{what}: unexpected bytes {cur} at {off:#x}; this is not the iOS 7 cache this step was made for")
        for off, new, what in todo:
            f.seek(off)
            f.write(bytes.fromhex(new))
            print(f"cache: {what}")


def insert_libs(plist, libs):
    """The launchd job (bytes) with these libraries loaded into it as well."""
    job = plistlib.loads(plist)
    env = job.setdefault("EnvironmentVariables", {})
    old = [x for x in env.get("DYLD_INSERT_LIBRARIES", "").split(":") if x]
    env["DYLD_INSERT_LIBRARIES"] = ":".join(old + ["/" + x for x in libs if "/" + x not in old])
    return plistlib.dumps(job)


def gpu_files(ios10, stage):
    """[(source, path on the phone)] of the GPU files the stage doesn't have."""
    out = []
    for top, pattern in GPU_FILES:
        n = 0
        for d, _, files in os.walk(os.path.join(ios10, top)):
            for name in sorted(files):
                src = os.path.join(d, name)
                if "_CodeSignature" in d or os.path.islink(src) or not re.fullmatch(pattern, os.path.relpath(src, os.path.join(ios10, top))):
                    continue
                n += 1
                rel = os.path.relpath(src, ios10).replace("IOAccelerator.framework", "IOAccelerat10.framework")   # Skeuse's name for it
                if not os.path.lexists(os.path.join(stage, rel)):
                    out.append((src, rel))
        if not n:
            sys.exit(f"{top}: not in this iOS 10.2.1 system")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tools", required=True, help="tools/ of the Skeuse release (port_rootfs_6s.py)")
    ap.add_argument("--stage", required=True, help="staged iOS 7.1.2 + Skeuse rootfs")
    ap.add_argument("--ios10", required=True, help="the iPhone 6s's own iOS 10.2.1 system")
    ap.add_argument("--owners", required=True, help="owners.json from overlay.py apply; added files are recorded in it")
    a = ap.parse_args()
    sys.path.insert(0, a.tools)
    from port_rootfs_6s import Port
    with open(os.path.join(a.stage, "System/Library/CoreServices/SystemVersion.plist"), "rb") as f:
        build = plistlib.load(f)["ProductBuildVersion"]
    if build != "11D257":
        sys.exit(f"{a.stage} is iOS build {build}, not 7.1.2 (11D257)")

    p = Port(a.stage, a.ios10, a.owners, False, "6s")
    patch_cache(p.s(DSC))
    p.aliases()
    p.multitouch()
    p.wifi()
    p.bluetooth()
    if p.warnings:   # bluetooth only warns; here a half-done step must not reach a phone
        sys.exit("the 6s step is incomplete: " + "; ".join(p.warnings))
    if not os.path.isfile(p.s(GLENGINE[1].lstrip("/") + "/GLEngin1")):
        sys.exit("the OpenGL engine is missing from the Skeuse overlay")
    p.link(*GLENGINE)
    gpu = gpu_files(a.ios10, a.stage)
    for src, rel in gpu:
        p.mkdirs(os.path.dirname(rel))
        p.copy(src, rel)
    print(f"GPU: {len(gpu)} missing files added")
    if os.path.lexists(p.s(SANDBOXD)):
        os.remove(p.s(SANDBOXD))
        print("sandboxd turned off")
    p.owners.pop(SANDBOXD, None)
    p.copy(os.path.join(HERE, "H6ISP.mediacapture"), CAMERA, 0o755)
    p.copy(os.path.join(HERE, "skeuse_zoom7.dylib"), ZOOM, 0o755)
    p.copy(os.path.join(HERE, "skeuse_align7.dylib"), ALIGN, 0o755)
    p.copy(os.path.join(HERE, "skeuse_vibe7.dylib"), VIBE, 0o755)
    for job, libs in ((BACKBOARDD, (ZOOM, ALIGN)), (MEDIASERVERD, (VIBE,))):
        with open(p.s(job), "rb") as f:
            data = insert_libs(f.read(), libs)
        with open(p.s(job), "wb") as f:
            f.write(data)
    p.copy(os.path.join(HERE, "skeuse_batt7"), BATT, 0o755)
    p.copy(os.path.join(HERE, "com.skeuse.batt7.plist"), BATT_JOB)
    if os.path.lexists(p.s(GAUGE_PLUGIN)):
        shutil.rmtree(p.s(GAUGE_PLUGIN))
    for rel in [r for r in p.owners if r == GAUGE_PLUGIN or r.startswith(GAUGE_PLUGIN + "/")]:
        del p.owners[rel]
    print("camera, display scaling, vibration and battery level installed")

    import json
    for rel in (CAMERA, ZOOM, ALIGN, VIBE, BATT, BATT_JOB):
        assert stat.S_ISREG(p.owners[rel][3])
    with open(a.owners + ".tmp", "w") as f:
        json.dump(p.owners, f)
    os.replace(a.owners + ".tmp", a.owners)
    print("iPhone 6s iOS 7 step done")


if __name__ == "__main__":
    main()
