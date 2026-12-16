# Skeuse Manager dev tool: read-only boot-log pull from the phone through the SSH ramdisk.
# usage (from installer/): python3 -m skeuse_installer.pull_logs     -> work/logs/pull_<time>/
import os
import sys
import threading
import time

from . import core, ramdisk, restore, stages


class ConsoleUI:
    def log(self, s):
        print(s, flush=True)

    def set_subs(self, items, key=None):
        if key:
            print(f"== {key}", flush=True)

    def set_progress(self, pct, text=""):
        pass

    def headline(self, *a):
        pass

    def confirm(self, title, text, yes="Yes", cancel_label="No"):
        print(f"[{title}] {text} -> {yes}", flush=True)
        return True

    def ask_sudo_password(self, prompt_text=""):
        import getpass
        return getpass.getpass(prompt_text + " ")

    def dfu_wizard(self):
        print(">>> Put the phone in DFU mode now (waiting)...", flush=True)
        while core.device_mode() not in ("dfu", "pwned-dfu"):
            time.sleep(1)


def main():
    c = stages.Ctx(ConsoleUI(), core.State(), threading.Event())
    stages._ensure_tools(c)
    r = restore.Restorer(c)
    rd = ramdisk.Ramdisk(c)
    rd.boot(r)
    rd.connect()
    out = os.path.join(core.REPO, "work", "logs", "pull_" + time.strftime("%H%M%S"))
    os.makedirs(out, exist_ok=True)
    rd.run("mkdir -p /mnt1 /mnt2; /sbin/mount_hfs -o rdonly /dev/disk0s1s1 /mnt1 2>&1 || /sbin/mount_hfs /dev/disk0s1s1 /mnt1 2>&1; "
           "/sbin/mount_hfs -o rdonly /dev/disk0s1s2 /mnt2 2>&1 || /sbin/mount_hfs /dev/disk0s1s2 /mnt2 2>&1")
    _, ls = rd.run("ls -la /mnt2 /mnt2/log /mnt2/mobile/Library/Logs /mnt2/mobile/Library/Logs/CrashReporter /mnt2/logs 2>&1")
    open(os.path.join(out, "ls.txt"), "w").write(ls)
    _, tarb = rd.run("cd /mnt2 && find log logs mobile/Library/Logs root/Library/Logs wireless/Library/Logs -type f -size -3000k 2>/dev/null "
                     "| tar -cf - -T - 2>/dev/null", timeout=300, raw=True)
    open(os.path.join(out, "logs.tar"), "wb").write(tarb)
    os.system(f"cd '{out}' && tar -xf logs.tar 2>/dev/null")
    rd.run("umount /mnt1 /mnt2 2>/dev/null; sync")
    print("pulled to", out, flush=True)
    rd.reboot()


if __name__ == "__main__":
    sys.exit(main())
