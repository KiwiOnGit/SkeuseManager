#!/bin/sh
# Rebuilds skscreen (arm64 iOS) on macOS with the Command Line Tools; no iOS SDK needed. LDID = path to ldid.
set -e
cd "$(dirname "$0")"
: "${LDID:=../../data/legacy-ios-kit/Legacy-iOS-Kit-main/bin/macos/ldid}"
clang -target arm64-apple-ios14.0 -isysroot "$(xcrun --sdk macosx --show-sdk-path)" -Wno-incompatible-sysroot \
  -O2 -D_FORTIFY_SOURCE=0 -fno-stack-protector -Wall -c skscreen.c -o skscreen.o
ld -arch arm64 -platform_version ios 14.0 14.0 -o skscreen skscreen.o libSystem.tbd
rm skscreen.o
"$LDID" -Sskscreen.entitlements skscreen
