#!/bin/sh
# Starts Skeuse Manager (CLI by default; pass --gui for the deprecated Tk window). Uses your Python (3.9-3.13); otherwise downloads a private one (no sudo).
cd "$(dirname "$0")" || exit 1
PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin"  # Finder starts apps with a short PATH
HERE=$(pwd)
say() { echo "$1"; [ "$(uname -s)" = Darwin ] && osascript -e "display notification \"$1\" with title \"Skeuse Manager\"" >/dev/null 2>&1; true; }
die() { echo "$1"; [ "$(uname -s)" = Darwin ] && osascript -e "display alert \"Skeuse Manager\" message \"$1\"" >/dev/null 2>&1; exit 1; }
NEED='import sys,ensurepip; sys.exit(not (3,9)<=sys.version_info[:2]<=(3,13))'
for arg in "$@"; do
  [ "$arg" = "--gui" ] && NEED='import sys,tkinter,ensurepip; sys.exit(not (3,9)<=sys.version_info[:2]<=(3,13) or tkinter.TkVersion<8.6)' && break
done
ok() { "$1" -c "$NEED" 2>/dev/null; }
has_pylib() { "$1" -c "import os,sys; sys.exit(not os.path.isdir(os.path.join(sys.argv[1], 'data', 'pylib-%d.%d' % sys.version_info[:2])))" "$HERE" 2>/dev/null; }
PY=
if [ -z "$SKEUSE_PRIVATE_PYTHON" ]; then
  # Prefer a suitable Python that already has data/pylib-X.Y installed so existing libraries are reused.
  for c in python3.12 python3.13 python3.11 python3.10 python3.9 python3; do
    p=$(command -v "$c" 2>/dev/null) && ok "$p" && has_pylib "$p" && PY=$p && break
  done
  if [ -z "$PY" ]; then
    for c in python3.12 python3.13 python3.11 python3.10 python3.9 python3; do
      p=$(command -v "$c" 2>/dev/null) && ok "$p" && PY=$p && break
    done
  fi
fi
if [ -z "$PY" ]; then
  PRIV="$HERE/data/python/python/bin/python3"
  if [ ! -x "$PRIV" ]; then
    case "$(uname -s)-$(uname -m)" in
      Darwin-arm64) T=aarch64-apple-darwin;; Darwin-x86_64) T=x86_64-apple-darwin;;
      Linux-x86_64) T=x86_64-unknown-linux-gnu;; Linux-aarch64|Linux-arm64) T=aarch64-unknown-linux-gnu;;
      *) die "Unsupported system: $(uname -sm)";;
    esac
    say "Downloading Python (one time, about 30 MB). Skeuse Manager starts when it finishes."
    rm -rf "$HERE/data/python"; mkdir -p "$HERE/data/python.part" || exit 1
    URL=$(curl -fsSL https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest |
          grep -o '"browser_download_url": *"[^"]*cpython-3\.12\.[0-9]*%2B[0-9]*-'"$T"'-install_only\.tar\.gz"' | head -1 | sed 's/.*"\(http[^"]*\)"/\1/')
    [ -n "$URL" ] || die "Could not find a Python download. Check your internet connection."
    curl -fL "$URL" -o "$HERE/data/python.tgz" && tar -xzf "$HERE/data/python.tgz" -C "$HERE/data/python.part" && mv "$HERE/data/python.part" "$HERE/data/python" && rm -f "$HERE/data/python.tgz" || die "Could not download Python. Check your internet connection."
  fi
  PY=$PRIV
fi
if [ "$(uname -s)" = Linux ]; then  # menu entry with the app icon, user-level (no root)
  D="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$D" && cat > "$D/skeuse-manager.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Skeuse Manager
Comment=Set up and boot legacy iOS on an iPhone SE or iPhone 6s
Exec=$HERE/launch.sh
Icon=$HERE/assets/icon.png
Terminal=true
Categories=Utility;
EOF
fi
exec "$PY" "$HERE/skeuse_installer.py" "$@"
