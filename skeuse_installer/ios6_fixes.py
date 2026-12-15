# Skeuse Manager - fixes applied to the iOS 6 system volume from the SSH ramdisk, right after the data volume is rebuilt.
#
# 1. launchctl. iOS 6.1.4's /bin/launchctl decides at 0x6654 (file offset 0x5654) whether code signing is "enforced":
#    it reads kern.bootargs and looks for cs_enforcement_disable= / launchctl_enforce_codesign=. When neither is there,
#    readfile() only takes jobs from the xpcd cache (xpcd_cache.dylib, __TEXT,__xpcd_cache) and refuses every plist
#    that is not in Apple's cache: "launchctl: no plist was returned for: <path>". Then no com.skeuse.* job starts
#    (seploader, usbprobe, mtlcd, securityd10, ...): no SEP -> keybag -> lockdownd -> backboardd/SpringBoard hang until
#    the watchdog resets the phone, and with GPU mode on backboardd crashes in AGXMetalA9 because mtlcd isn't running.
#    On some phones the boot args never reach the kernel (seen on N69AP: `sysctl kern.bootargs` = "-v" although
#    turdusra1n logs "Sent xargs msg" with the full string), so launchctl always lands in the cache-only path.
#    Fix: that function returns 0 ("not enforced"), so launchctl always reads plists from disk. When the boot args do
#    arrive this changes nothing, because launchctl reads from disk then anyway.
# 2. sshd host key. The rootfs has no /etc/ssh host keys and nothing generates them, so OpenSSH 6.7 exits with
#    "no hostkeys available" and the Finish step can never connect. A per-phone RSA key (PEM) is created here.
import hashlib
import io
import struct

LAUNCHCTL = "/mnt1/bin/launchctl"
LAUNCHCTL_ORIG = "/mnt1/bin/launchctl.orig"
SSH_DIR = "/mnt1/private/etc/ssh"

ENFORCE_FN_OFF = 0x5654                                   # VA 0x6654 in iOS 6.1.4 (10B350) launchctl
ENFORCE_FN_STOCK = bytes.fromhex("f0b503afadf5826d44f6f040")  # push {r4-r7,lr}; add r7,sp,#0xc; sub.w sp,...; movw r0,...
ENFORCE_FN_PATCHED = bytes.fromhex("00207047")            # movs r0, #0; bx lr


def _code_directory(data):
    """Offset of the CodeDirectory blob in a 32-bit Mach-O, or None."""
    if struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACE:
        return None
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off, sig = 28, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x1D:  # LC_CODE_SIGNATURE
            sig = struct.unpack_from("<I", data, off + 8)[0]
        off += size
    if sig is None or struct.unpack_from(">I", data, sig)[0] != 0xFADE0CC0:
        return None
    for i in range(struct.unpack_from(">I", data, sig + 8)[0]):
        slot, boff = struct.unpack_from(">II", data, sig + 12 + 8 * i)
        if slot == 0:
            return sig + boff
    return None


def patch_launchctl(data):
    """Returns (patched bytes or None, message). Only patches the exact stock iOS 6.1.4 function."""
    data = bytearray(data)
    cur = bytes(data[ENFORCE_FN_OFF:ENFORCE_FN_OFF + len(ENFORCE_FN_STOCK)])
    if cur[:4] == ENFORCE_FN_PATCHED:
        return None, "launchctl is already patched"
    if cur != ENFORCE_FN_STOCK or b"launchctl_enforce_codesign=" not in data:
        return None, "launchctl is not the expected iOS 6.1.4 build; left unchanged"
    cd = _code_directory(data)
    if cd is None:
        return None, "launchctl has no code directory; left unchanged"
    data[ENFORCE_FN_OFF:ENFORCE_FN_OFF + 4] = ENFORCE_FN_PATCHED
    # keep the page hash valid (the CMS signature is not checked with AMFI's boot-arg patches)
    hash_off = struct.unpack_from(">I", data, cd + 16)[0]
    ncode, code_limit = struct.unpack_from(">II", data, cd + 28)
    hsize, htype, _platform, page_shift = data[cd + 36], data[cd + 37], data[cd + 38], data[cd + 39]
    psize = 1 << page_shift
    page = ENFORCE_FN_OFF // psize
    if page >= ncode or htype not in (1, 2):
        return None, "launchctl code directory is unexpected; left unchanged"
    digest = (hashlib.sha1 if htype == 1 else hashlib.sha256)(bytes(data[page * psize:min((page + 1) * psize, code_limit)])).digest()
    data[cd + hash_off + page * hsize:cd + hash_off + (page + 1) * hsize] = digest[:hsize]
    return bytes(data), "launchctl patched to read LaunchDaemons from disk"


def make_host_key():
    """(private PEM bytes, public line bytes) for /etc/ssh/ssh_host_rsa_key. PEM ("BEGIN RSA PRIVATE KEY") for OpenSSH 6.7."""
    import paramiko
    key = paramiko.RSAKey.generate(2048)
    buf = io.StringIO()
    key.write_private_key(buf)
    return buf.getvalue().encode(), f"ssh-rsa {key.get_base64()} root@iPhone\n".encode()
