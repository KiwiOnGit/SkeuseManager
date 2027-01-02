# Skeuse Manager - the terminal front end. Runs the same steps as the window (stages.py); only the questions and the
# progress are drawn here. Everything the tools print scrolls past as it arrives.
# SPDX-License-Identifier: GPL-2.0-or-later
import argparse
import datetime
import getpass
import os
import shutil
import signal
import sys
import threading
import time

from . import build, core, devices, restore, stages, toolchain, updater

TTY = sys.stdout.isatty() and sys.stdin.isatty()
COLOR = TTY and os.environ.get("NO_COLOR") is None and os.environ.get("TERM") != "dumb"


def _c(code):
    return f"\033[{code}m" if COLOR else ""


RESET, BOLD = _c("0"), _c("1")
SHINE, BLUE, DEEP = _c("38;5;153"), _c("38;5;75"), _c("38;5;68")
GREY, TRACK = _c("38;5;245"), _c("38;5;239")
GREEN, YELLOW, RED = _c("38;5;78"), _c("38;5;221"), _c("38;5;203")

LOGO = """\
..XXXXXXXXXXXXX..
.XX...........XX.
XX.............XX
X...............X
X...XXXX.XXXX...X
X...X....X......X
X...XXXX.XXX....X
X......X.X......X
X...XXXX.XXXX...X
X...............X
XX.............XX
.XX...........XX.
..XXXXXXXXXXXXX..
.................""".splitlines()


# ------------------------------------------------------------------ output
class Screen:
    """Scrolling text, with two status lines kept at the bottom: the tool's own bar (e.g. Uploading [===>   ]) and
    the overall install bar below it. The tool line only shows while a tool is reporting progress."""

    def __init__(self):
        self.lock = threading.RLock()
        self.tool = ""      # the tool's line: Uploading [===>      ]  44%
        self.status = ""    # the overall install line
        self.drawn = 0      # how many status lines are on screen
        self.last = None
        self.tool_last = None

    def width(self):
        return shutil.get_terminal_size((80, 24)).columns

    def line(self, s=""):
        with self.lock:
            self._erase()
            print(s, flush=True)
            self._draw()

    def _rows(self):
        return [r for r in (self.tool, self.status) if r]

    def _erase(self):
        if TTY and self.drawn:
            sys.stdout.write("\r" + (f"\033[{self.drawn - 1}A" if self.drawn > 1 else "") + "\033[J")
            self.drawn = 0

    def _draw(self):
        if TTY:
            rows = self._rows()
            if rows:
                sys.stdout.write("\n".join(rows))
                sys.stdout.flush()
            self.drawn = len(rows)

    def _redraw(self, attr, value):
        with self.lock:
            self._erase()
            setattr(self, attr, value)
            self._draw()

    def set_tool(self, pct, label):
        """The tool's own bar, Legacy iOS Kit style: Uploading [=====>     ]  44%."""
        with self.lock:
            if not TTY:  # piped: one line per tenth or label change (not the 100% one: that prints as a finished line)
                key = (None if pct is None else int(pct) // 10, label)
                if label and pct is not None and pct < 100 and key != self.tool_last:
                    self.tool_last = key
                    print(f"  {label} {int(pct)}%", flush=True)
                return
            if pct is None and not label:
                if self.tool:
                    self._redraw("tool", "")
                return
            # Same gutter as the scrolling lines above it, so the tool's bar reads as part of the tool's output
            # (and not as a second install bar next to the overall one below).
            w = max(16, min(30, self.width() - len(label) - 12))
            if pct is None:
                self._redraw("tool", f"  {TRACK}│{RESET} {BLUE}…{RESET} {GREY}{label[:self.width() - 9]}{RESET}")
                return
            pct = max(0, min(100, pct))
            full = int(pct * w / 100)
            fill = "=" * full + (">" if full < w else "")
            bar = f"{BLUE}{fill}{TRACK}{' ' * (w - len(fill))}{RESET}"
            self._redraw("tool", f"  {TRACK}│{RESET} {GREY}{label[:24]}{RESET} [{bar}] {int(pct):3d}%")

    def set_status(self, pct, text):
        with self.lock:
            if not TTY:  # piped: one line per new message or tenth
                key = (None if pct is None else int(pct) // 10, text.split("  ")[0])
                if (text or pct is not None) and key != self.last:
                    self.last = key
                    print(f"  {'' if pct is None else f'{int(pct)}% '}{text}".rstrip(), flush=True)
                return
            if pct is None:
                status = f"  {BLUE}…{RESET} {text[:self.width() - 6]}" if text else ""
            else:
                n = 24
                full = int(max(0, min(pct, 100)) * n / 100)
                bar = f"{BLUE}{'█' * full}{TRACK}{'█' * (n - full)}{RESET}"
                status = f"  {bar} {int(pct):3d}%  {GREY}{text[:max(0, self.width() - n - 12)]}{RESET}"
            self._redraw("status", status)

    def clear_status(self):
        """Hide both bars (before a prompt or a line of output that takes over the screen)."""
        with self.lock:
            self._erase()
            self.tool = self.status = ""


out = Screen()


def say(s=""):
    out.line(s)


def ok(s, note=""):
    say(f"  {GREEN}✓{RESET} {s}" + (f"  {GREY}{note}{RESET}" if note else ""))


def warn(s):
    say(f"  {YELLOW}!{RESET} {s}")


def heading(s):
    say(f"\n{BLUE}==>{RESET} {BOLD}{s}{RESET}")


def paragraph(text):
    import textwrap
    for p in text.split("\n"):
        for ln in textwrap.wrap(p, min(out.width(), 92) - 6) or [""]:
            say("    " + ln)


# ------------------------------------------------------------------ input
_prompting = False


class _Prompt:
    """While we wait for the user, Ctrl-C (or the end of input) cancels."""

    def __enter__(self):
        global _prompting
        out.clear_status()
        _prompting = True

    def __exit__(self, kind, *_):
        global _prompting
        _prompting = False
        if kind in (KeyboardInterrupt, EOFError):
            say()
            raise core.Cancelled()


def ask(prompt=""):
    with _Prompt():
        return input(f"  {YELLOW}?{RESET} {prompt}")


def secret(prompt):
    with _Prompt():
        return getpass.getpass(f"  ? {prompt}")


def _key(fd):
    import select
    b = os.read(fd, 1)
    if not b:
        raise EOFError
    if b == b"\033" and select.select([fd], [], [], 0.05)[0]:
        return {b"[A": "up", b"[B": "down", b"OA": "up", b"OB": "down"}.get(os.read(fd, 2), "")
    return {b"\n": "enter", b"\r": "enter", b" ": "space", b"k": "up", b"j": "down", b"\033": "q"}.get(b, b.decode("latin1"))


def _interactive(render, handle, watch=None, clean=()):
    """Redraw a small block in place until handle(key) returns something other than None."""
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    n = 0
    with _Prompt():
        try:
            tty.setcbreak(fd)
            while True:
                rows = render()
                w = out.width() - 1
                sys.stdout.write("\033[?25l" + (f"\033[{n}A" if n else "") + "\r\033[J")
                for label, note in rows:   # label may hold colour codes; only the plain note is cut to fit
                    visible = len(__import__("re").sub(r"\033\[[0-9;]*m", "", label))
                    sys.stdout.write(f"{label}{GREY}{note[:max(0, w - visible)]}{RESET}\n")
                sys.stdout.flush()
                n = len(rows)
                while watch and not select.select([fd], [], [], 1)[0]:
                    if watch():
                        sys.stdout.write(f"\033[{n}A\r\033[J")
                        return "watch"
                r = handle(_key(fd))
                if r is not None:
                    sys.stdout.write(f"\033[{n}A\r\033[J")
                    return r
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            if clean:   # keys pressed while the menu was waiting for the phone: drop them
                import termios as _t
                _t.tcflush(fd, _t.TCIFLUSH)
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()


def choose(items, watch=None):
    """items: (label, note). Returns the index, or None for q. Arrows or a number.
    Returns "watch" if watch() turns true while the menu is waiting."""
    if not TTY:
        for i, (label, note) in enumerate(items, 1):
            say(f"  {i}  {label}  {note}")
        while True:
            a = ask("Number (q to cancel): ").strip()
            if a == "q":
                return None
            if a.isdigit() and 0 < int(a) <= len(items):
                return int(a) - 1
    cur = [0]
    w = max(len(x[0]) for x in items) + 3

    def render():
        rows = []
        for i, (label, note) in enumerate(items):
            mark = f"{BLUE}❯{RESET} {BOLD}" if i == cur[0] else "  "
            rows.append((f"  {mark}{i + 1}  {label.ljust(w)}{RESET}", note))
        return rows + [("", ""), ("  ", "↑↓ or a number, Enter to choose, q to go back")]

    def handle(k):
        if k in ("up", "down"):
            cur[0] = (cur[0] + (1 if k == "down" else -1)) % len(items)
        elif k == "q":
            return -1
        elif k == "enter":
            return cur[0]
        elif k.isdigit() and 0 < int(k) <= len(items):
            return int(k) - 1

    r = _interactive(render, handle, watch, clean=("flush",) if watch else ())
    if r == "watch":
        return r
    if r < 0:
        return None
    ok(items[r][0])
    return r


def switches(items, on, locked):
    """items: (key, label, note). Returns {key: bool}."""
    def flip(i):
        k = items[i][0]
        if k not in locked:
            on[k] = not on[k]

    if not TTY:
        for i, (k, label, note) in enumerate(items, 1):
            say(f"  {i}  [{'x' if on[k] else ' '}] {label}")
        for a in ask("Numbers to switch, then Enter: ").split():
            if a.isdigit() and 0 < int(a) <= len(items):
                flip(int(a) - 1)
        return on
    cur = [0]

    def render():
        rows = []
        for i, (k, label, note) in enumerate(items):
            sw = f"{BLUE}━━●{RESET}" if on[k] else f"{TRACK}●━━{RESET}"
            mark = f"{BLUE}❯{RESET}" if i == cur[0] else " "
            text = f"  {mark} {sw}  {BOLD if i == cur[0] else ''}{label.ljust(27)}{RESET}"
            rows.append((text, ("always on. " if k in locked else "") + note))
        return rows + [("", ""), ("  ", "↑↓ to move, Space to switch, Enter to continue")]

    def handle(k):
        if k in ("up", "down"):
            cur[0] = (cur[0] + (1 if k == "down" else -1)) % len(items)
        elif k == "space":
            flip(cur[0])
        elif k == "q":
            raise KeyboardInterrupt
        elif k == "enter":
            return True

    _interactive(render, handle)
    for k, label, _ in items:
        say(f"    {GREEN + '✓' if on[k] else GREY + '·'}{RESET} {label}")
    return on


# ------------------------------------------------------------------ DFU
def _phone_art(power_side, hold):
    side = power_side and "power" in hold
    top = not power_side and "power" in hold
    lit = YELLOW + BOLD
    r = [f"╭─────────{lit + '▄▄' + RESET + GREY if top else '──'}╮ ", "│    ──     │ "]
    for i in range(5):
        r.append(f"│           {lit + '█' + RESET + GREY if side and i in (0, 1) else '│'} ")
    r += [f"│    {lit + '(●)' + RESET + GREY if 'home' in hold else '( )'}    │ ", "╰───────────╯ "]
    return [f"  {GREY}{x}{RESET}" for x in r]


def _in_dfu():
    return core.device_mode() in ("dfu", "pwned-dfu")


def enter_or_dfu(prompt, cancel):
    """Wait for Enter, but stop waiting as soon as the phone shows up in DFU mode (True then)."""
    if not TTY:
        ask(prompt)
        return _in_dfu()
    import select
    import termios
    with _Prompt():
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
        sys.stdout.write(f"  {YELLOW}?{RESET} {prompt}")
        sys.stdout.flush()
        while True:
            if select.select([sys.stdin], [], [], 1)[0]:
                if not sys.stdin.readline():
                    raise EOFError
                return False
            if cancel.is_set():
                raise core.Cancelled()
            if _in_dfu():
                termios.tcflush(sys.stdin, termios.TCIFLUSH)
                say()
                return True


def dfu_guide(cancel):
    dev = devices.current()
    pb = dev.power_button
    phases = [(3, f"Hold the {pb} (power) button", {"power"}),
              (10, f"Keep holding {pb}, hold HOME too", {"power", "home"}),
              (10, f"Let go of {pb}, keep holding HOME", {"home"})]
    heading("Put the phone into DFU mode")
    if _in_dfu():
        ok("The phone is already in DFU mode")
        return
    paragraph(f"Connect the {dev.short} with a USB-A to Lightning cable (USB-C to Lightning cables don't work in DFU "
              "mode) and turn the phone completely off.")
    while True:
        for i, (secs, what, _) in enumerate(phases, 1):
            say(f"    {i}. {what} ({secs} s)")
        if enter_or_dfu("Press Enter for a countdown, or enter DFU on your own and this carries on ", cancel):
            ok("DFU mode")
            return
        n = 0
        for i, (secs, what, hold) in enumerate(phases):
            if not TTY:
                say(f"    {i + 1}. {what}")
            for left in range(secs, 0, -1):
                if cancel.is_set():
                    raise core.Cancelled()
                if _in_dfu():
                    ok("DFU mode")
                    return
                if TTY:
                    art = _phone_art(pb.lower() != "top", hold)
                    text = [""] * len(art)
                    for j, (_, w, _h) in enumerate(phases):
                        text[1 + j] = (f"{GREEN}✓ {GREY}{w}" if j < i else f"{YELLOW}{BOLD}❯ {w}" if j == i
                                       else f"  {GREY}{w}") + RESET
                    text[5] = f"{BOLD}{left:2d}{RESET} second" + ("s" if left != 1 else "")
                    sys.stdout.write((f"\033[{n}A" if n else "") + "\r\033[J" + "".join(a + "  " + t + "\n" for a, t in zip(art, text)))
                    sys.stdout.flush()
                    n = len(art)
                time.sleep(1)
        say("    Let go of HOME. Checking for the phone...")
        for _ in range(10):
            if _in_dfu():
                ok("DFU mode")
                return
            if cancel.is_set():
                raise core.Cancelled()
            time.sleep(1)
        warn("The phone did not enter DFU mode. This is common on the first try.")
        paragraph(f"An Apple logo means {pb} was held too long; 'Connect to iTunes' means it went into Recovery instead.")
        pick = choose([("Try again", ""), ("Cancel", "")], watch=_in_dfu)
        if pick == "watch":
            ok("DFU mode")
            return
        if pick != 0:
            raise core.Cancelled()


# ------------------------------------------------------------------ the interface stages.py talks to
class Terminal:
    def __init__(self, state):
        self.state = state
        self.cancel = threading.Event()  # replaced by the running pipeline's
        self.logf = None
        self.log_path = None
        self.subs = []
        self.active = None
        self.failed = False
        self.bar_label = ""
        self.overall = stages.Overall()
        self.bar_text = ""

    def begin_run(self, kind):
        if self.logf:
            self.logf.close()
        self.log_path = os.path.join(core.LOG_DIR, datetime.datetime.now().strftime(kind + "-%Y%m%d-%H%M%S.log"))
        self.logf = open(self.log_path, "a", buffering=1)
        self.flog(f"Skeuse Manager log ({kind}, terminal); {sys.platform}, Python {sys.version.split()[0]}")
        say(f"  {GREY}Log: {self.log_path}{RESET}")

    def flog(self, s):
        try:
            self.logf.write(datetime.datetime.now().strftime("%H:%M:%S ") + s + "\n")
        except (ValueError, AttributeError):
            pass

    def log(self, s):
        self.flog(s)
        bar = core.bar_line(str(s))
        if bar:   # the tool's own bar (the line above the overall one); only the finished one stays in the scrollback
            label, pct = bar
            if pct < 100:
                self.bar_label = label
                out.set_tool(pct, label)
                return
            self.bar_label = ""
            out.set_tool(None, "")
            s = f"{label} 100%"
        for ln in str(s).splitlines() or [""]:
            say(f"  {TRACK}│{RESET} {GREY}{ln}{RESET}")

    def set_tool(self, pct, label=""):
        out.set_tool(pct, label)

    def _ios_text(self, s):
        return s.replace("iOS 6", "iOS 7") if self.state.get("ios") == "7" else s

    def _draw_overall(self):
        pct = self.overall.percent()
        text = self.bar_text
        if self.overall.step is not None and 0 <= self.overall.step < len(stages.STEPS) and text:
            name = self._ios_text(stages.STEPS[self.overall.step][1])
            if name.lower() not in text.lower():
                text = f"{name} · {text}"
        if pct is None:
            out.set_status(None, text)
        else:
            out.set_status(pct, text)

    def set_skipped(self, keys):
        self.overall.set_skipped(keys)
        self._draw_overall()

    def set_step(self, i):
        out.set_tool(None, "")
        self.overall.set_step(i)
        self.bar_text = ""
        out.clear_status()
        if i < len(stages.STEPS):
            title = self._ios_text(stages.STEPS[i][1])
            self.flog(f"== step {i + 1}: {title}")
            heading(f"Step {i + 1} of {len(stages.STEPS)}: {title}")
        self._draw_overall()

    def headline(self, title, sub=""):
        out.clear_status()
        self.flog(f"-- {title}: {sub}")
        say(f"\n  {BOLD}{title}{RESET}" + (f"  {GREY}{sub}{RESET}" if sub else ""))

    def set_subs(self, items, active):
        if items is not None:
            self.subs = list(items)
            self.active = None
        keys = [k for k, _ in self.subs]
        self.overall.set_subs(items, active)
        if active == "done":
            out.clear_status()
            if self.active in keys:
                ok(dict(self.subs)[self.active])
            self.active = None
        elif active in keys and active != self.active:
            out.clear_status()
            if self.active in keys and keys.index(self.active) < keys.index(active):
                ok(dict(self.subs)[self.active])
            self.active = active
            self.bar_text = ""
            self.flog(f"   > {active}")
            say(f"  {BLUE}●{RESET} {BOLD}{dict(self.subs)[active]}{RESET}  {GREY}{keys.index(active) + 1}/{len(keys)}{RESET}")
        self._draw_overall()

    def set_progress(self, pct, text):
        """pct: progress within the current sub-step; text: what it is doing. The bottom bar shows the install overall."""
        self.overall.set_progress(pct)
        if text:
            self.bar_text = text
        self._draw_overall()

    def say(self, title, text):
        self.flog(f"[dialog] {title}: {text}")
        heading(title)
        paragraph(text)
        if TTY:
            ask("Press Enter to go on ")

    def _buttons(self, title, text, labels):
        heading(title)
        paragraph(text)
        return choose([(x, "") for x in labels])

    def confirm(self, title, text, ok="Continue", cancel_label="Cancel"):
        if ok == "Erase and continue":  # the point of no return: a key press is not enough
            heading(title)
            paragraph(text)
            r = ask(f"Type {BOLD}erase{RESET} to go on, anything else to stop: ").strip().lower() == "erase"
        else:
            r = self._buttons(title, text, [ok, cancel_label]) == 0
        self.flog(f"[dialog] {title}: {text} -> {ok if r else cancel_label}")
        return r

    def choice(self, title, text, options):
        i = self._buttons(title, text, [label for label, _ in options])
        return None if i is None else options[i][1]

    def pick_activation(self, options):
        mode = "hack"  # the only one offered so far, as in the window
        dev = devices.current(self.state)
        heading("Activation: Hacktivation")
        paragraph(next(t for _, v, t in options if v == mode))
        heading("Skeuse enhancements")
        paragraph("Choose what is on at first start. You can change these later on the phone in Settings → Skeuse.")
        items = list(stages.ENHANCEMENTS)
        family = dev.key in ("6s", "6splus")
        if family:
            items.insert(0, ("fullscreen", "Full-Screen Apps", "use the whole display"))
        locked = {"tweaks"} if family else set()   # the 6s full-screen app fix is itself a tweak
        saved = self.state.get("enhancements") or {}
        on = {k: True if k in locked else bool(saved.get(k, True)) for k, _, _ in items}
        self.state.set("enhancements", switches(items, on, locked))
        veteris = choose([("Also install Veteris", "App Store workaround"), ("Skip Veteris", "")])
        if veteris is None:
            raise core.Cancelled()
        self.state.set("veteris", veteris == 0)
        return mode

    def pick_file(self, title, text):
        heading(title)
        paragraph(text)
        path = os.path.expanduser(ask("Path to the .ipsw (Enter to cancel): ").strip().strip("'\""))
        return path if os.path.isfile(path) else None

    def dfu_wizard(self):
        dfu_guide(self.cancel)

    def ask_password(self):
        heading("Protect your phone's SSH")
        paragraph("SSH lets a computer log in to your phone over USB or Wi-Fi. Skeuse ships with it on and a well-known "
                  "password, so please pick your own. Not sure what SSH is? You don't need it: turn it off.")
        pick = choose([("Set a password", ""), ("Turn SSH off", "")])
        if pick is None:
            raise core.Cancelled()
        if pick == 1:
            return None
        while True:
            a = secret("New password: ")
            if len(a) < 6 or " " in a:
                warn("Use at least 6 characters, with no spaces.")
            elif a != secret("Type it again: "):
                warn("The two passwords don't match.")
            else:
                return a

    def ask_sudo_password(self, prompt_text=""):
        paragraph("Legacy iOS Kit needs your Linux user password (sudo) to start its bundled usbmuxd for the SSH "
                  "ramdisk. It goes straight to sudo and is never saved or logged.")
        return secret("Password: ")

    def _done(self, title, text=""):
        out.clear_status()
        say(f"\n  {GREEN}✓{RESET} {BOLD}{title}{RESET}")
        if text:
            paragraph(text)
        say()

    def finished(self):
        ios7 = self.state.get("ios") == "7"
        note = ("Finish the setup screens on the phone (experimental: it may sit on the activation screen). "
                if ios7 else "Finish the setup screens on the phone. ")
        self._done(f"iOS {'7' if ios7 else '6'} is installed",
                   note + "Skeuse boots through your computer: after the phone has been powered off or restarted, run  ./skeuse boot")

    def finished_update(self, version, booted=True):
        self._done(f"Skeuse updated to {version}", "Your apps, data and settings were kept."
                   if booted else "Your data was kept. Now boot the phone from the computer that holds your boot files.")

    def finished_check(self):
        self._done("Check finished")

    def finished_debug(self, report_path):
        self._done("Debug report saved", f"Attach this file to your GitHub issue:\n{report_path}")

    def finished_boot(self):
        self._done("Your phone is starting", "You can unplug it once it reaches the lock screen.")

    def stopped(self):
        out.clear_status()
        self.failed = True
        say(f"\n  {YELLOW}Stopped.{RESET} Your progress is saved; run the same command to carry on.\n")

    def fatal(self, msg):
        out.clear_status()
        self.failed = True
        say(f"\n  {RED}✗ Something unexpected happened{RESET}")
        paragraph(f"{msg}\nLog: {self.log_path}\nFor a report to attach to an issue, run  ./skeuse report\n")


# ------------------------------------------------------------------ actions
def run(ui, pipeline):
    """Run a pipeline on this thread, so it can ask questions. Ctrl-C asks it to stop; twice forces it."""
    ui.cancel = pipeline.cancel
    ui.failed = False

    def interrupt(*_):
        if _prompting or pipeline.cancel.is_set():
            raise KeyboardInterrupt
        pipeline.cancel.set()
        warn("Stopping... (Ctrl-C again to force)")

    old = signal.signal(signal.SIGINT, interrupt)
    try:
        if isinstance(pipeline, stages.BootOnly):
            ui.finished = ui.finished_boot
        pipeline.run()
    finally:
        signal.signal(signal.SIGINT, old)
        ui.__dict__.pop("finished", None)
        out.clear_status()
    return 1 if ui.failed else 0


def installed(state):
    dev = devices.current(state)
    return bool(devices.installed_release(state, dev) or restore.boot_files_ready(dev))


def reset_progress(state):
    for k in ("step", "rd_done", "ios6_restored", "var_fixed", "veteris_done", "rd_finish"):
        state.set(k, 0 if k == "step" else False)


def _pick_ios(ui, state, dev, requested=None):
    beta = bool(state.get("beta_images", False))
    if requested == "7":
        if not beta:
            warn("iOS 7.1.2 is a beta image. Enable Beta images in Settings first (./skeuse settings).")
            return None
        if dev is not devices.SE:
            warn(f"iOS 7.1.2 beta is only supported on iPhone SE (selected: {dev.name}).")
            return None
        if not ui.confirm("iOS 7 is an experimental beta",
                          "iOS 7.1.2 for iPhone SE is still experimental (GPU, Wi-Fi, Bluetooth, Camera, Maps, Weather, "
                          "Safari & Wallpapers work; AirDrop transfers and YouTube in-page video are still WIP).\n\n"
                          "Only continue if you are testing and okay with restoring your phone again.",
                          "Continue", cancel_label="Back"):
            return None
        return "7"
    if requested == "6":
        return "6"
    if beta and dev is devices.SE:
        while True:
            heading("Choose iOS version")
            pick = choose([
                ("iOS 6.1.4", "the classic look"),
                ("iOS 7.1.2 (beta)", "experimental flat redesign for iPhone SE"),
            ])
            if pick is None:
                return None
            if pick == 0:
                return "6"
            if ui.confirm("iOS 7 is an experimental beta",
                          "iOS 7.1.2 for iPhone SE is still experimental (GPU, Wi-Fi, Bluetooth, Camera, Maps, Weather, "
                          "Safari & Wallpapers work; AirDrop transfers and YouTube in-page video are still WIP).\n\n"
                          "Only continue if you are testing and okay with restoring your phone again.",
                          "Continue", cancel_label="Back"):
                return "7"
    if beta and dev is not devices.SE:
        say(f"  {GREY}Note: iOS 7.1.2 beta is only supported on iPhone SE; installing iOS 6.1.4 on {dev.short}.{RESET}")
    return "6"


def cmd_install(ui, state, args):
    dev = devices.current(state)
    owner = state.get("progress_device") or args.last_device
    beta = bool(state.get("beta_images", False))
    if owner and owner != dev.key:
        reset_progress(state)
    if state.get("ios") == "7" and (not beta or dev is not devices.SE):
        reset_progress(state)
        state.set("ios", "6")
    if getattr(args, "ios", None) == "7" and (not beta or dev is not devices.SE):
        _pick_ios(ui, state, dev, requested="7")
        return 1
    start = int(state.get("step", 0) or 0)
    start = start if 0 < start < len(stages.STEPS) else 0
    if start and getattr(args, "ios", None) and args.ios != (state.get("ios") or "6"):
        reset_progress(state)
        start = 0
    cur_ios = state.get("ios") or "6"
    if start:
        heading(f"Install iOS {cur_ios} on your {dev.name}")
        paragraph("Everything on the phone is erased. Back it up first. Allow about an hour and 15 GB of free space, stay "
                  "online, and keep the phone plugged in with a USB-A to Lightning cable.")
        pick = choose([("Resume", f"at “{stages.STEPS[start][1].replace('iOS 6', 'iOS ' + cur_ios)}”"),
                       ("Start over", "from the first step")])
        if pick is None:
            return 0
        if pick == 1:
            reset_progress(state)
            start = 0
    if start == 0:
        chosen = _pick_ios(ui, state, dev, requested=getattr(args, "ios", None))
        if not chosen:
            return 0
        if chosen != state.get("ios"):
            reset_progress(state)
        state.set("ios", chosen)
        cur_ios = chosen
        heading(f"Install iOS {cur_ios} on your {dev.name}")
        paragraph("Everything on the phone is erased. Back it up first. Allow about an hour and 15 GB of free space, stay "
                  "online, and keep the phone plugged in with a USB-A to Lightning cable.")
        pick = choose([("Start", ""), ("Cancel", "")])
        if pick != 0:
            return 0
    state.set("progress_device", dev.key)
    ui.begin_run("install")
    return run(ui, stages.Pipeline(ui, state, start))


def cmd_boot(ui, state, args):
    return run(ui, stages.BootOnly(ui, state))


def cmd_update(ui, state, args):
    if state.get("ios") == "7":
        warn("In-place updates are only available for Skeuse (iOS 6.1.4).")
        return 1
    say(f"  {GREY}Looking for the latest Skeuse release...{RESET}")
    info = updater.check_skeuse(devices.installed_release(state))
    dev = devices.current(state)
    if not ui.confirm("Update Skeuse without erasing",
                      f"This updates your {dev.short} to Skeuse {info['version'] if info else 'the latest release'} in place. "
                      "Only Skeuse system files and the kernel change; your apps, photos, settings, activation and tweaks "
                      "are kept. You'll be guided into DFU mode.", "Update Skeuse"):
        return 0
    return run(ui, stages.UpdatePhone(ui, state, info))


def cmd_check(ui, state, args):
    if not ui.confirm("Check the phone", "The phone must be activated and at the Home screen on iOS 15.8.8. A temporary "
                      "tool starts on it and only reads files; nothing is erased.", "Check"):
        return 0
    return run(ui, stages.CheckKey(ui, state))


def cmd_report(ui, state, args):
    return run(ui, stages.DebugReport(ui, state))


def cmd_doctor(ui, state, args):
    dev = devices.current(state)
    heading("This computer")
    ok("Python".ljust(18), sys.version.split()[0])
    ok("Skeuse Manager".ljust(18), updater.VERSION)
    for name, good, note in (("Python libraries", toolchain.libs_ready(), "installed"),
                             ("turdus_merula", bool(toolchain.turdus_dir()), "found")):
        if good:
            ok(name.ljust(18), note)
        else:
            warn(f"{name.ljust(18)}  not downloaded yet (install does this)")
    free = shutil.disk_usage(core.DATA).free / 1e9
    (ok if free > (25 if core.IS_LINUX else 15) else warn)(f"{'Free space'.ljust(18)}  {free:.0f} GB")
    heading(dev.name)
    ok("USB".ljust(18), {"dfu": "in DFU mode", "pwned-dfu": "in DFU mode", "recovery": "in Recovery mode",
                         "normal": "running normally"}.get(core.device_mode(), "no phone found"))
    ok("Skeuse".ljust(18), devices.installed_release(state, dev) or "not installed from this computer")
    ok("Boot files".ljust(18), "saved on this computer" if restore.boot_files_ready(dev) else "none")
    say()
    return 0


SETTINGS_TOGGLES = [
    ("beta_images",  "Beta images (iOS 7.1.2)", "show experimental WIP versions like iOS 7.1.2 (iPhone SE only)", False),
    ("veteris",      "Install Veteris",         "include Veteris App Store workaround during iOS 6 setup",    True),
    ("auto_update",  "Check for updates",       "check for Skeuse Manager updates",                           True),
    ("auto_install", "Auto-install updates",    "apply Skeuse Manager updates automatically",                 True),
]


def _set_setting(state, key, value):
    state.set(key, value)
    if key == "beta_images" and not value and state.get("ios") == "7":
        state.set("ios", "6")
        reset_progress(state)


def _check_updates_action(ui, state):
    say(f"  {GREY}Checking GitHub for updates...{RESET}")
    info = updater.check()
    sk_info = updater.check_skeuse(devices.installed_release(state))
    if not info:
        if updater.last_error:
            return f"could not check: {updater.last_error}"
        if sk_info:
            return f"Manager is up to date; Skeuse {sk_info['version']} is available for your phone"
        return f"up to date (Manager {updater.VERSION})"
    if os.path.isdir(os.path.join(core.APP_DIR, ".git")):
        return f"Manager {info['version']} available (git checkout: update with git pull)"
    if ui.confirm(f"Update Skeuse Manager to {info['version']}",
                  f"Skeuse Manager {info['version']} is available (installed: {updater.VERSION}). Install it now?",
                  "Update now", cancel_label="Later"):
        say(f"  {GREY}Downloading Skeuse Manager {info['version']}...{RESET}")
        updater.apply(info)
        ok(f"Updated to Skeuse Manager {info['version']}; restarting...")
        updater.restart()
    return f"Manager {info['version']} available"


def cmd_settings(ui, state, args, in_menu=False):
    dev = devices.current(state)
    inst_rel = devices.installed_release(state, dev)
    upd_note = "Skeuse Manager & Skeuse OS"
    back_label = "Back" if in_menu else "Done"
    back_note = "return to main menu" if in_menu else "save and exit"

    while True:
        heading("Settings")
        ver_line = f"Skeuse Manager {updater.VERSION}" + (f"  ·  Phone: Skeuse {inst_rel}" if inst_rel else "")
        say(f"  {GREY}{ver_line}{RESET}")
        say(f"  {GREY}Data: {core.DATA}{RESET}")
        say(f"  {GREY}Logs: {core.LOG_DIR}{RESET}")
        say()

        actions = [("check_now", "Check for updates now", upd_note), ("back", back_label, back_note)]

        if not TTY:
            for i, (k, label, note, default) in enumerate(SETTINGS_TOGGLES, 1):
                mark = "x" if bool(state.get(k, default)) else " "
                say(f"  {i}  [{mark}] {label.ljust(26)} {note}")
            say()
            for j, (_, label, note) in enumerate(actions, len(SETTINGS_TOGGLES) + 1):
                say(f"  {j}  {label.ljust(30)} {note}")
            a = ask("Number to toggle/run (Enter or q to go back): ").strip().lower()
            if a in ("", "q"):
                return 0
            if a.isdigit():
                idx = int(a) - 1
                if 0 <= idx < len(SETTINGS_TOGGLES):
                    k, label, _, default = SETTINGS_TOGGLES[idx]
                    nv = not bool(state.get(k, default))
                    _set_setting(state, k, nv)
                    ok(label, "on" if nv else "off")
                    continue
                act_idx = idx - len(SETTINGS_TOGGLES)
                if 0 <= act_idx < len(actions):
                    act = actions[act_idx][0]
                    if act == "back":
                        return 0
                    upd_note = _check_updates_action(ui, state)
                    continue
            warn("Choose one of the listed numbers, or press Enter to go back.")
            continue

        cur = [0]
        total = len(SETTINGS_TOGGLES) + len(actions)

        def render():
            rows = []
            for i, (k, label, note, default) in enumerate(SETTINGS_TOGGLES):
                on = bool(state.get(k, default))
                sw = f"{BLUE}━━●{RESET}" if on else f"{TRACK}●━━{RESET}"
                mark = f"{BLUE}❯{RESET}" if i == cur[0] else " "
                text = f"  {mark} {sw}  {BOLD if i == cur[0] else ''}{label.ljust(26)}{RESET}"
                rows.append((text, note))
            rows.append(("", ""))
            for j, (_, label, note) in enumerate(actions):
                idx = len(SETTINGS_TOGGLES) + j
                mark = f"{BLUE}❯{RESET} {BOLD}" if idx == cur[0] else "  "
                rows.append((f"  {mark}{j + 1}    {label.ljust(26)}{RESET}", note))
            return rows + [("", ""), ("  ", "↑↓ to move, Space/Enter to switch or select, 1-2 or q to go back")]

        def handle(k):
            if k in ("up", "down"):
                cur[0] = (cur[0] + (1 if k == "down" else -1)) % total
            elif k == "q":
                return "back"
            elif k in ("space", "enter") and cur[0] < len(SETTINGS_TOGGLES):
                key, _, _, default = SETTINGS_TOGGLES[cur[0]]
                _set_setting(state, key, not bool(state.get(key, default)))
            elif k == "enter":
                return actions[cur[0] - len(SETTINGS_TOGGLES)][0]
            elif k.isdigit() and 0 < int(k) <= len(actions):
                return actions[int(k) - 1][0]

        res = _interactive(render, handle)
        if res == "back":
            return 0
        if res == "check_now":
            upd_note = _check_updates_action(ui, state)


COMMANDS = {"boot": (cmd_boot, "start an installed phone"), "update": (cmd_update, "update Skeuse, keeping your data"),
            "install": (cmd_install, "install iOS 6 or beta images (erases the phone)"),
            "check": (cmd_check, "check the phone's device key"), "report": (cmd_report, "save a debug report"),
            "doctor": (cmd_doctor, "check this computer"), "settings": (cmd_settings, "beta images, updates and defaults")}


def banner(state):
    dev = devices.current(state)
    have = devices.installed_release(state, dev)
    status = f"Skeuse {have}" if have else "installed" if installed(state) else "Skeuse isn't installed from this computer"
    beta_line = f"{YELLOW}Beta images: ON{RESET}  {GREY}(iOS 7.1.2 on iPhone SE){RESET}" if state.get("beta_images") else ""
    side = ["", f"{BOLD}Skeuse Manager{RESET} {GREY}{updater.VERSION}{RESET}", f"{GREY}iOS 6 on newer iPhones{RESET}", "",
            f"{BOLD}{dev.name}{RESET}", status, beta_line]
    say()
    for n, i in enumerate(range(0, len(LOGO), 2)):
        tint = SHINE if n < 3 else BLUE if n < 4 else DEEP
        art = "".join(" ▀▄█"[(a == "X") + 2 * (b == "X")] for a, b in zip(LOGO[i], LOGO[i + 1]))
        say(f"  {tint}{art}{RESET}   {side[n]}")


def menu(ui, state, args):
    while True:
        banner(state)
        dev = devices.current(state)
        beta = bool(state.get("beta_images")) and dev is devices.SE
        keys = ["boot", "update", "install"] if installed(state) else ["install", "update"]
        keys += ["check", "report", "doctor", "settings"]
        install_label = (("Install again (iOS 6 / 7 beta)" if beta else "Install again") if installed(state)
                         else ("Install iOS 6 / 7 (beta)" if beta else "Install iOS 6"))
        labels = {"boot": f"Start the {dev.short}", "update": "Update Skeuse", "install": install_label,
                  "check": "Check the phone's key", "report": "Debug report", "doctor": "Check this computer",
                  "settings": "Settings"}
        items = [(labels[k], COMMANDS[k][1]) for k in keys] + [("Different phone", "SE, 6s or 6s Plus"), ("Quit", "")]
        pick = choose(items)
        if pick is None or pick == len(items) - 1:
            return 0
        if pick < len(keys):
            k = keys[pick]
            if k == "settings":
                cmd_settings(ui, state, args, in_menu=True)
                continue
            return COMMANDS[k][0](ui, state, args)
        phones = [devices.by_key(k) for k in ("se", "6s", "6splus")]
        which = choose([(d.name, "") for d in phones])
        if which is not None:
            if phones[which] is not dev:   # another phone needs its own IPSW: start over
                reset_progress(state)
                if phones[which] is not devices.SE and state.get("ios") == "7":
                    state.set("ios", "6")
            devices.select(phones[which], state)


def main(argv):
    p = argparse.ArgumentParser(prog="skeuse", description="Skeuse Manager in the terminal. With no command: a menu.",
                                epilog="\n".join(f"  {k:8} {v[1]}" for k, v in COMMANDS.items()) +
                                "\n\nDeprecated: pass --gui to launch the legacy Tk window (no further updates).",
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", nargs="?", choices=COMMANDS, metavar="command")
    p.add_argument("--phone", choices=["se", "6s", "6splus"], help="which iPhone (default: the one connected or used last)")
    p.add_argument("--ios", choices=["6", "7"], help="which iOS to install (7 requires Beta images in settings)")
    p.add_argument("--gui", action="store_true", help="launch the deprecated Tk GUI (no further updates)")
    args = p.parse_args(argv)
    if not (core.IS_MAC or core.IS_LINUX):
        print("Skeuse Manager runs on macOS and Linux.")
        return 1
    state = core.State()
    args.last_device = state.get("device")   # before --phone or the connected phone replaces it
    devices.migrate_installed(state)
    if args.phone:
        os.environ["SKEUSE_DEVICE"] = args.phone
        devices.select(devices.by_key(args.phone), state)
    else:
        devices.detect_and_select(state)
    restore.migrate_boot_files(devices.current(state))
    ui = Terminal(state)
    try:
        return (COMMANDS[args.command][0] if args.command else menu)(ui, state, args)
    except (core.Cancelled, KeyboardInterrupt, EOFError):
        ui.stopped()
        return 130
