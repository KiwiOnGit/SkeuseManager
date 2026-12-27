#!/usr/bin/env python3
"""Skeuse Manager: put iOS 6 on an iPhone SE (experimentally, an iPhone 6s). Runs on macOS and Linux with plain Python 3.9+ (needs Tk)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    if "--build-only" in sys.argv:  # headless: download everything and build the IPSW, no phone needed
        from skeuse_installer import headless
        return headless.build_only()
    if sys.argv[1:2] == ["cli"]:  # the terminal front end: ./skeuse
        from skeuse_installer import cli
        return cli.main(sys.argv[2:])
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit("Skeuse Manager needs Python with Tk. Run ./launch.sh, which fetches a suitable Python if yours has none.")
    from skeuse_installer import core, gui
    gui.App(core.State()).mainloop()


if __name__ == "__main__":
    sys.exit(main())
