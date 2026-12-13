# Skeuse Manager

Set up and boot [Skeuse](https://github.com/KiwiOnGit/Skeuse): iOS 6.1.4 on an iPhone SE (1st generation). macOS and Linux, no admin rights.

![Choose an iOS version](docs/picker.png)

## What it does

- **Sets up the phone.** Downloads Apple's own firmware, applies the Skeuse release, restores the phone and starts it. Everything on the phone is erased.
- **Boots it.** Skeuse starts through your computer (a tethered boot) every time the phone is powered off or restarts. The "Boot my phone" button reuses the files saved during setup; nothing is erased.
- **Optional apps.** Veteris, an App Store workaround, is downloaded from its author's repo and installed with AppSync Unified.
- **Stays current.** It checks this repository's releases and updates itself (Settings turns that off).

## Run it

    ./launch.sh          # or open "Skeuse Manager.app" on macOS

It uses your Python if it has Tk, otherwise it fetches a private one. You need your iPhone SE (1st gen), a good USB cable, about 15 GB free and an internet connection. Linux needs `usbmuxd` running plus `curl xxd zip unzip bash`.

![Settings](docs/settings.png)

## What gets downloaded

All at run time into `data/`; none of it is in this repository:

- Skeuse's own tools, overlay and kernel patch, from the [Skeuse release](https://github.com/KiwiOnGit/Skeuse/releases). These hold no Apple files, only Skeuse's files and binary patches against your own copy of the firmware.
- Apple firmware (iOS 15.8.8, 10.2.1, 6.1.4) straight from Apple's servers.
- turdus_merula (sep.lol) for the restore and tethered boot, and Legacy iOS Kit (LukeZGD, GPLv3), of which only its SSH ramdisk is used to copy activation files.
- Helper Python libraries, and Veteris if you leave it ticked.

## Notes

- This is experimental software that erases the phone. Back it up first. No warranty; see the license.
- Not affiliated with or endorsed by Apple. iOS and iPhone are Apple trademarks.
- Licensed GPL-2.0-or-later. To cut a release: bump `VERSION` in `skeuse_installer/updater.py`, run `./make_release.sh`, and attach `skeuse-manager.tar.gz` and its `.sha256` to a GitHub release.
