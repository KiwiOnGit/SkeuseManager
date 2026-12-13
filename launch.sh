#!/bin/sh
# Starts Skeuse Manager. Uses your Python (3.9-3.13, with Tk); otherwise downloads a private one (no sudo).
cd "$(dirname "$0")" || exit 1
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin"  # Finder starts apps with a short PATH
HERE=$(pwd)
ok() { "$1" -c 'import sys,tkinter,ensurepip; sys.exit(not (3,9)<=sys.version_info[:2]<=(3,13) or tkinter.TkVersion<8.6)' 2>/dev/null; }
PY=
if [ -z "$SKEUSE_PRIVATE_PYTHON" ]; then
  for c in python3.12 python3.13 python3.11 python3.10 python3.9 python3; do
    p=$(command -v "$c" 2>/dev/null) && ok "$p" && PY=$p && break
  done
fi
if [ -z "$PY" ]; then
  PRIV="$HERE/data/python/python/bin/python3"
  if [ ! -x "$PRIV" ]; then
    case "$(uname -s)-$(uname -m)" in
      Darwin-arm64) T=aarch64-apple-darwin;; Darwin-x86_64) T=x86_64-apple-darwin;;
      Linux-x86_64) T=x86_64-unknown-linux-gnu;; Linux-aarch64|Linux-arm64) T=aarch64-unknown-linux-gnu;;
      *) echo "Unsupported system: $(uname -sm)"; exit 1;;
    esac
    echo "Downloading a private Python (one time, about 30 MB)..."
    mkdir -p "$HERE/data/python" || exit 1
    URL=$(curl -fsSL https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest |
          grep -o '"browser_download_url": *"[^"]*cpython-3\.12\.[0-9]*%2B[0-9]*-'"$T"'-install_only\.tar\.gz"' | head -1 | sed 's/.*"\(http[^"]*\)"/\1/')
    [ -n "$URL" ] || { echo "Could not find a Python download."; exit 1; }
    curl -fL "$URL" -o "$HERE/data/python.tgz" && tar -xzf "$HERE/data/python.tgz" -C "$HERE/data/python" && rm -f "$HERE/data/python.tgz" || exit 1
  fi
  PY=$PRIV
fi
if [ "$(uname -s)" = Linux ]; then  # menu entry with the app icon, user-level (no root)
  D="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$D" && cat > "$D/skeuse-manager.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Skeuse Manager
Comment=Put iOS 6 on an iPhone SE
Exec=$HERE/launch.sh
Icon=$HERE/assets/icon.png
Terminal=false
Categories=Utility;
EOF
fi
exec "$PY" "$HERE/skeuse_installer.py" "$@"
