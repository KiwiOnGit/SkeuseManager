#!/bin/bash
# Rebuilds the five armv7s binaries in this folder (needs a Mac with Xcode's command line tools).
#   build.sh SKEUSE_CHECKOUT      # the tools of a Skeuse release or a git checkout (tools/ondevice/...)
set -euo pipefail
SK=$(cd "${1:?usage: build.sh SKEUSE_CHECKOUT}" && pwd); cd "$(dirname "$0")"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
CC="xcrun clang -target armv7s-apple-ios6.0 -marm -fno-stack-protector -Wno-incompatible-sysroot"
LD="xcrun ld -arch armv7s -dylib -platform_version ios 6.0 6.0 -undefined dynamic_lookup"
for n in zoom align vibe; do
  $CC -mfloat-abi=softfp -O1 -fno-builtin -D_FORTIFY_SOURCE=0 -c skeuse_${n}7.c -o "$T/$n.o"
  $LD -install_name /usr/lib/skeuse_${n}7.dylib -o skeuse_${n}7.dylib "$T/$n.o" "$SK/tools/ondevice/tbd/libSystem.tbd"
done
# Camera: Skeuse's iOS 6 plug-in (full-resolution photos, autofocus that settles) with what iOS 7 needs and the 6s's normal
# video mode. See the comments in the patch.
cp "$SK/tools/ondevice/h6isp_mediacapture.c" "$T/h6isp.c"
patch -s -F0 "$T/h6isp.c" h6isp_ios7_6s.patch || { echo "h6isp_mediacapture.c changed: update h6isp_ios7_6s.patch"; exit 1; }
$CC -O2 -c "$T/h6isp.c" -o "$T/h6isp.o"
$LD -install_name /System/Library/MediaCapture/H6ISP.mediacapture -exported_symbol _H6ISPCaptureDeviceCreate \
  -o H6ISP.mediacapture "$T/h6isp.o" "$SK/tools/ondevice/tbd/libSystem.tbd"
# Battery level: tested on this Mac first, then built. The .tbd files only name the functions it uses.
$CC -mfloat-abi=softfp -O1 -fno-builtin -Wall -Wno-incompatible-library-redeclaration -c skeuse_batt7.c -o "$T/batt.o"
xcrun clang -g -fsanitize=address,undefined -Wno-incompatible-library-redeclaration -Wno-deprecated-declarations -o "$T/batt_test" skeuse_batt7_test.c
"$T/batt_test"
tbd() { printf -- '--- !tapi-tbd-v3\narchs: [ armv7s ]\nplatform: ios\ninstall-name: %s\nexports:\n  - archs: [ armv7s ]\n    symbols: [ %s ]\n...\n' "$1" "$2"; }
F=/System/Library/Frameworks
tbd $F/CoreFoundation.framework/CoreFoundation "_CFDictionaryCreateMutable, _CFDictionarySetValue, _CFNumberCreate, _CFRelease, _CFStringCreateWithCString, _kCFAllocatorDefault, _kCFBooleanFalse, _kCFBooleanTrue, _kCFTypeDictionaryKeyCallBacks, _kCFTypeDictionaryValueCallBacks" > "$T/CF.tbd"
tbd $F/IOKit.framework/Versions/A/IOKit "_IOConnectCallScalarMethod, _IOObjectRelease, _IORegistryEntrySetCFProperties, _IOServiceClose, _IOServiceGetMatchingService, _IOServiceMatching, _IOServiceOpen" > "$T/IOKit.tbd"
xcrun ld -arch armv7s -platform_version ios 6.0 6.0 -e _main -o skeuse_batt7 "$T/batt.o" "$SK/tools/ondevice/tbd/libSystem.tbd" "$T/CF.tbd" "$T/IOKit.tbd"
codesign -f -s - -i com.skeuse.batt7 skeuse_batt7
codesign -f -s - skeuse_zoom7.dylib skeuse_align7.dylib skeuse_vibe7.dylib H6ISP.mediacapture
