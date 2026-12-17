#!/bin/sh
echo "$(date +%s) start.sh $0" >> "$HOME/Library/Logs/SkeuseManager-launch.log"
# Gatekeeper runs a quarantined app from a read-only copy (nullfs mount of the original): find the real folder.
alert() { osascript -e "display alert \"Skeuse Manager\" message \"$1\"" >/dev/null 2>&1; exit 1; }
D=$(cd "$(dirname "$0")/../../.." && pwd)
if [ ! -f "$D/launch.sh" ]; then
  R=$(cd "$(dirname "$0")/../.." && pwd)
  D=$(dirname "$(mount | grep -F " on $R " | sed 's/ on .*//')")
  xattr -dr com.apple.quarantine "$D" 2>/dev/null
fi
/bin/sh "$D/launch.sh" "$@" 2>>"$HOME/Library/Logs/SkeuseManager-launch.log" </dev/null &
sleep 1
cat "$D/launch.sh" >/dev/null 2>&1 || alert "macOS blocked access to $D. Move the Skeuse Manager folder to your home folder or Applications, or allow it in System Settings > Privacy & Security > Files & Folders."
wait
