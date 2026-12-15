# Skeuse Manager

Set up and boot [Skeuse](https://github.com/KiwiOnGit/Skeuse): iOS 6.1.4 on an iPhone SE (1st generation). macOS and Linux.

![Choose an iOS version](docs/picker.png)

## What it does

- **Sets up the phone.** Downloads Apple's own firmware, applies the Skeuse release, restores the phone and starts it. Everything on the phone is erased.
- **Boots it.** Skeuse starts through your computer (a tethered boot) every time the phone is powered off or restarts. The "Boot my phone" button reuses the files saved during setup; nothing is erased.
- **Optional apps.** Veteris, an App Store workaround, is downloaded from its author's repo and installed with AppSync Unified.
- **Stays current.** It checks this repository's releases and updates itself (Settings turns that off).

## Run it

    ./launch.sh          # or open "Skeuse Manager.app" on macOS

It uses your Python if it has Tk, otherwise it fetches a private one. You need your iPhone SE (1st gen), a good USB cable, about 15 GB free (25 GB on Linux while the image is built) and an internet connection. Linux needs `usbmuxd` running plus `curl xxd zip unzip bash`.

![Settings](docs/settings.png)

## What gets downloaded

Fetched on first run into `data/`:

- Skeuse's own tools, overlay and kernel patch, from the [Skeuse release](https://github.com/KiwiOnGit/Skeuse/releases). Skeuse's own files, plus binary patches that apply to the firmware you downloaded.
- Apple firmware (iOS 15.8.8, 10.2.1, 6.1.4) straight from Apple's servers.
- turdus_merula (sep.lol) for the restore and tethered boot, and Legacy iOS Kit (LukeZGD, GPLv3), of which only its SSH ramdisk is used to copy activation files.
- Helper Python libraries, and Veteris if you leave it ticked.

## Notes

- Setup erases the phone, backup any data important to you on it.
- GPL-2.0-or-later. To cut a release: bump `VERSION` in `skeuse_installer/updater.py`, run `./make_release.sh`, and attach `skeuse-manager.tar.gz` and its `.sha256` to a GitHub release.

## Credits

- **[KiwiOnGit](https://github.com/KiwiOnGit)** — Maintainer
- **[TJDownchurch](https://github.com/TJDownchurch)** — Contributor (PR #14: `/bin/launchctl` boot-args gate patch, `sshd` host key generation, and iOS 15 SSH ramdisk `mount_hfs` fix)
