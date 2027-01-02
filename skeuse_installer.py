#!/usr/bin/env python3
"""Skeuse Manager: set up and boot legacy iOS on iPhone SE, 6s and 6s Plus. Runs on macOS and Linux with Python 3.9-3.13."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    if "--build-only" in sys.argv:  # headless: download everything and build the IPSW, no phone needed
        from skeuse_installer import headless
        return headless.build_only()
    if "--gui" in sys.argv[1:] and "--help" not in sys.argv[1:] and "-h" not in sys.argv[1:]:  # deprecated Tk window (kept for compatibility, no further updates)
        print("Warning: the Tk GUI is deprecated and receives no further updates. Use the terminal CLI instead.",
              file=sys.stderr)
        try:
            import tkinter  # noqa: F401
        except ImportError:
            sys.exit("The deprecated GUI needs Python with Tk. Run ./launch.sh --gui, or omit --gui to use the CLI.")
        from skeuse_installer import core, gui
        gui.App(core.State()).mainloop()
        return 0
    argv = sys.argv[2:] if sys.argv[1:2] == ["cli"] else sys.argv[1:]
    from skeuse_installer import cli
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main())
