# Skeuse Manager - the phones Skeuse Manager knows: firmware, boards and kernel patches for each.
# iOS 6.1.4 runs on the SE, the 6s and the 6s Plus. iOS 7.1.2 runs on the SE and, experimentally, on the 6s. The 6s kernel deltas are
# ported from the SE's (Skeuse tools/port_kernel_n71.py) and come with the Skeuse release as kernel_n71 / kernel_n71m.
# The 6s Plus kernelcaches (n66 / n66m) differ from the 6s's only in __PRELINK_INFO, so the same deltas patch them.
# Releases made before that lack them; then they are read from disk (SKEUSE_6S_DELTAS) and checked against a sha256.
import os
import re

from . import core
from .core import StepError

# Firmware, verified against api.ipsw.me (sha1, size). Apple still serves all of them.
SE_IPSW10 = dict(
    name="iPhoneSE_10.2.1_14D27_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.2.1/031-96769-20170112-61558B4E-D81D-11E6-9610-F301D55B5B9D/iPhoneSE_10.2.1_14D27_Restore.ipsw",
    sha1="a091a70b44f8aeb347408447c15d1718f8c9962a", size=2355627938, label="iOS 10.2.1 for iPhone SE")
SE_IPSW1033 = dict(
    name="iPhone_4.0_64bit_10.3.3_14G60_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.3.3/091-23133-20170719-CA8E78E6-6977-11E7-968B-2B9100BA0AE3/iPhone_4.0_64bit_10.3.3_14G60_Restore.ipsw",
    sha1="46067e863e47f93bc867e865063bd8848cd80e9e", size=2541278062, label="iOS 10.3.3 for iPhone SE")
SE_IPSW15 = dict(
    name="iPhone_4.0_64bit_15.8.8_19H422_Restore.ipsw",
    url="https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77321/C113B49D-5014-4DEA-9C43-9AA3D772355B/iPhone_4.0_64bit_15.8.8_19H422_Restore.ipsw",
    sha1="cf4309309ba1194915669302db5394c03c635180", size=5229896987, label="iOS 15.8.8 for iPhone SE")
S6_IPSW10 = dict(
    name="iPhone_4.7_10.2.1_14D27_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.2.1/031-96803-20170112-6151BFBE-D81D-11E6-8553-F701D55B5B9D/iPhone_4.7_10.2.1_14D27_Restore.ipsw",
    sha1="41e5be8034576b1edaaeab0e05cf789d12eb76df", size=2509287159, label="iOS 10.2.1 for iPhone 6s")
S6_IPSW1033 = dict(
    name="iPhone_4.7_10.3.3_14G60_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.3.3/091-23441-20170719-CA9B0570-6977-11E7-95CC-3F9100BA0AE3/iPhone_4.7_10.3.3_14G60_Restore.ipsw",
    sha1="c5e6caabd61022ed5580301cd8fec3c6c4bb4abf", size=2622984304, label="iOS 10.3.3 for iPhone 6s")
S6_IPSW15 = dict(
    name="iPhone_4.7_15.8.8_19H422_Restore.ipsw",
    url="https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77510/5D4563BF-445C-4D8D-AF56-0BAC336265F3/iPhone_4.7_15.8.8_19H422_Restore.ipsw",
    sha1="b8d93af9335b4182cf4ed5160cf4ca63e25d131a", size=5270350276, label="iOS 15.8.8 for iPhone 6s")
S6P_IPSW10 = dict(
    name="iPhone_5.5_10.2.1_14D27_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.2.1/031-96800-20170112-6151CD56-D81D-11E6-A447-F501D55B5B9D/iPhone_5.5_10.2.1_14D27_Restore.ipsw",
    sha1="3789e2d4ce7788300c494682b9b2d3aef7c7541e", size=2683716466, label="iOS 10.2.1 for iPhone 6s Plus")
S6P_IPSW1033 = dict(
    name="iPhone_5.5_10.3.3_14G60_Restore.ipsw",
    url="http://appldnld.apple.com/ios10.3.3/091-23338-20170719-CA990FD6-6977-11E7-AE41-3B9100BA0AE3/iPhone_5.5_10.3.3_14G60_Restore.ipsw",
    sha1="1831927426a74d28a9eb073f4e5403fd1f8a97c2", size=2852791665, label="iOS 10.3.3 for iPhone 6s Plus")
S6P_IPSW15 = dict(
    name="iPhone_5.5_15.8.8_19H422_Restore.ipsw",
    url="https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77536/9EE30DC1-EC4B-47CE-A002-24CD6B18947D/iPhone_5.5_15.8.8_19H422_Restore.ipsw",
    sha1="e44b9964d6a1cdaf8f3ed5d1675959da806301cf", size=5427724348, label="iOS 15.8.8 for iPhone 6s Plus")


class Device:
    def __init__(self, key, name, short, product_type, boards, ipsw10, ipsw1033, ipsw15, kernels, power_button,
                 hw_step=None, experimental=False, kernels7=None):
        self.key, self.name, self.short, self.product_type = key, name, short, product_type
        self.boards = boards            # {"n69ap": (cpid, bdid), ...}: DeviceClass in the BuildManifest
        self.ipsw10 = ipsw10            # the 10.2.1 IPSW the Skeuse IPSW is made from (SEP, iBoot, DeviceTree, kernel)
        self.ipsw1033, self.ipsw15 = ipsw1033, ipsw15
        self.kernels = kernels          # {board: ("release", key) | ("release", key, file name, sha256)}
        self.power_button = power_button  # "TOP" or "SIDE", for the DFU guide
        self.hw_step = hw_step          # Skeuse tool run on the staged rootfs for this phone's hardware, or None
        self.experimental = experimental
        self.kernels7 = kernels7        # iOS 7.1.2: {board: (file in ios7_6s/, sha256)}; None on the SE (release files) and where it is unsupported

    @property
    def ios7(self):                     # can iOS 7.1.2 be built for this phone?
        return self.key == "se" or bool(self.kernels7)

    def board_short(self, board):       # n69ap -> n69, n71map -> n71m: file names
        return board[:-2] if board.endswith("ap") else board

    def __repr__(self):
        return f"<Device {self.key} {self.product_type}>"


SE = Device("se", "iPhone SE (1st generation)", "iPhone SE", "iPhone8,4",
            {"n69ap": (0x8003, 0x02), "n69uap": (0x8000, 0x02)},
            SE_IPSW10, SE_IPSW1033, SE_IPSW15,
            {"n69ap": ("release", "kernel"), "n69uap": ("release", "kernel_n69u")}, "TOP")
IPHONE6S = Device("6s", "iPhone 6s", "iPhone 6s", "iPhone8,1",
                  {"n71ap": (0x8000, 0x04), "n71map": (0x8003, 0x04)},
                  S6_IPSW10, S6_IPSW1033, S6_IPSW15,
                  {"n71ap": ("release", "kernel_n71", "skeuse-kernel-n71.delta", "69ec12de55ff0b8f72a352845867938c0e4943e585a545d0c70e220e410a3966"),
                   "n71map": ("release", "kernel_n71m", "skeuse-kernel-n71m.delta", "243ebfb806d519742fd4b076a17bed5860afa9dd4c3ca70d2c00bec8c102e693")},
                  "SIDE", hw_step="port_rootfs_6s.py", experimental=True,
                  # the release's skeuse-kernel-ios7.delta put through its tools/port_kernel_n71.py, like kernel_n71 / kernel_n71m
                  kernels7={"n71ap": ("skeuse-kernel-ios7-n71.delta", "a63bcc02ddbfbce19f247bc252899ee6e0b40085596295c8ae9c7c0c9d441251"),
                            "n71map": ("skeuse-kernel-ios7-n71m.delta", "fdc96d2875701a65a15ed64446c88836cc9a154582cac9cf6fa1bbae16ac30f0")})
# The 6s Plus kernelcaches (n66 / n66m) are byte-identical to the 6s's (n71 / n71m) except __PRELINK_INFO,
# so the same Skeuse kernel deltas patch them.
IPHONE6SPLUS = Device("6splus", "iPhone 6s Plus", "iPhone 6s Plus", "iPhone8,2",
                      {"n66ap": (0x8000, 0x06), "n66map": (0x8003, 0x06)},
                      S6P_IPSW10, S6P_IPSW1033, S6P_IPSW15,
                      {"n66ap": ("release", "kernel_n71", "skeuse-kernel-n71.delta", "69ec12de55ff0b8f72a352845867938c0e4943e585a545d0c70e220e410a3966"),
                       "n66map": ("release", "kernel_n71m", "skeuse-kernel-n71m.delta", "243ebfb806d519742fd4b076a17bed5860afa9dd4c3ca70d2c00bec8c102e693")},
                      "SIDE", hw_step="port_rootfs_6splus.py", experimental=True)
ALL = (SE, IPHONE6S, IPHONE6SPLUS)

# The SE's 10.2.1 system image is the base the Skeuse overlay was made against (it checks every file it takes from it),
# so every phone needs it, whatever its own 10.2.1 IPSW is.
OVERLAY_IPSW10 = SE_IPSW10


def by_key(key):
    for d in ALL:
        if d.key == key:
            return d
    return None


def by_product_type(pt):
    for d in ALL:
        if d.product_type == pt:
            return d
    return None


def by_chip(cpid, bdid):
    """(device, board) for a DFU/Recovery CPID+BDID, else (None, None)."""
    for d in ALL:
        for board, ids in d.boards.items():
            if ids == (cpid, bdid):
                return d, board
    return None, None


def by_model(model):
    """(device, board) for a HardwareModel / hw.model such as N71AP, n69uap, else (None, None)."""
    m = (model or "").strip().lower()
    for d in ALL:
        if m in d.boards:
            return d, m
    return None, None


def deltas_dir():
    """Where kernel deltas live when the Skeuse release lacks them (SKEUSE_6S_DELTAS, else ../skeuse-6s/deltas)."""
    return os.environ.get("SKEUSE_6S_DELTAS") or os.path.join(os.path.dirname(core.APP_DIR), "skeuse-6s", "deltas")


def kernel_delta(dev, board, release_files):
    """Path of the verified kernel delta for one board: the release's (checked by fetch_release), else a file on disk."""
    k = dev.kernels[board]
    if k[1] in release_files:
        return release_files[k[1]]
    if len(k) < 4:
        raise StepError(f"This Skeuse release has no kernel for {board}.")
    name, sha = k[2], k[3]
    path = os.path.join(deltas_dir(), name)
    if not os.path.exists(path):
        raise StepError(f"This Skeuse release has no {dev.short} kernel patch, and {path} is missing.\n"
                        f"Use a newer Skeuse release, or set SKEUSE_6S_DELTAS to the folder that holds {name}.")
    if core.hash_file(path, "sha256") != sha:
        raise StepError(f"The {dev.short} kernel patch {path} is not the expected file (checksum mismatch).")
    return path


IOS7_6S = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ios7_6s")   # 6s files the Skeuse release does not have


def kernel_delta_7(dev, board):
    """Path of the verified iOS 7 kernel delta for a phone other than the SE."""
    name, sha = dev.kernels7[board]
    path = os.path.join(IOS7_6S, name)
    if not os.path.exists(path) or core.hash_file(path, "sha256") != sha:
        raise StepError(f"The {dev.short} iOS 7 kernel patch {path} is missing or damaged. Download Skeuse Manager again.")
    return path


# ---------------------------------------------------------------- which phone
_SER = re.compile(r"CPID:([0-9A-Fa-f]+).*?BDID:([0-9A-Fa-f]+)")


def connected():
    """(device, board, mode) of the phone on USB. board is None in normal mode. (None, None, None) when nothing is known."""
    for pid, ser in core.apple_usb_devices():
        if pid in (core.PID_DFU, core.PID_RECOVERY):
            m = _SER.search(ser)
            if m:
                d, b = by_chip(int(m.group(1), 16), int(m.group(2), 16))
                if d:
                    return d, b, "dfu" if pid == core.PID_DFU else "recovery"
    pt = core.normal_product_type()
    d = by_product_type(pt) if pt else None
    return (d, None, "normal") if d else (None, None, None)


_current = None


def current(state=None):
    """The phone this run is for: SKEUSE_DEVICE, else the one chosen earlier (state), else the iPhone SE."""
    global _current
    if _current:
        return _current
    key = os.environ.get("SKEUSE_DEVICE") or (state.get("device") if state else None)
    return by_key(key) or SE


def select(dev, state=None):
    global _current
    _current = dev
    if state is not None:
        state.set("device", dev.key)
    return dev


def installed_release(state, dev=None):
    """The Skeuse release this computer installed on `dev` (kept per phone), or None."""
    dev = dev or current(state)
    return (state.get("installed_releases") or {}).get(dev.key) or None


def set_installed(state, dev, release):
    """Record that `release` is now installed on `dev`."""
    rel = dict(state.get("installed_releases") or {})
    rel[dev.key] = release
    state.set("installed_releases", rel)


def migrate_installed(state):
    """Older versions kept one installed release in state["installed_release"], for whichever phone was installed
    last (the one in state["device"]). Move it to the per-phone map."""
    if state.get("installed") and not state.get("installed_releases") and state.get("installed_release"):
        state.set("installed_releases", {state.get("device") or SE.key: state.get("installed_release")})


def detect_and_select(state=None, log=None):
    """Use the phone on USB if there is one (and SKEUSE_DEVICE does not say otherwise); else keep current()."""
    forced = by_key(os.environ.get("SKEUSE_DEVICE") or "")
    if forced:
        return select(forced, state)
    d, board, mode = connected()
    if d:
        if log:
            log(f"Connected phone: {d.name} ({d.product_type}{', ' + board if board else ''}, {mode} mode)")
        return select(d, state)
    return select(current(state), state)
