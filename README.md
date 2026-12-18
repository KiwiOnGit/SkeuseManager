# Skeuse Manager

Set up and boot **[Skeuse](https://github.com/KiwiOnGit/Skeuse)** — legacy iOS versions on hardware that was never meant to run them. Currently supports **iOS 6.1.4** and **iOS 7.1.2** on the **iPhone SE (1st generation)**, with **future device support** and more devices and processors coming soon. Runs on macOS and Linux.

![Choose an iOS version](docs/picker.png)

## What it does

- **Sets up the phone.** Lets you pick a supported legacy iOS version, downloads Apple's firmware, applies the Skeuse release, restores the phone, and starts it. Everything on the phone is erased.
- **Boots it.** Skeuse starts through your computer (a tethered boot) every time the phone is powered off or restarts. The **"Boot my phone"** button reuses the files saved during setup; nothing is erased.
- **Optional apps.** Veteris, an App Store workaround, is downloaded from its author's repo and installed with AppSync Unified.
- **Stays current.** Checks this repository's releases and updates itself automatically (can be turned off in Settings).

## Run it

```bash
./launch.sh          # or open "Skeuse Manager.app" on macOS
```

It uses your system Python if it has Tk; otherwise it fetches a private one. You need a supported device (currently iPhone SE 1st gen, with future devices coming soon), a good USB cable, about 15 GB free (25 GB on Linux while the image is built), and an internet connection. Linux needs `usbmuxd` running plus `curl xxd zip unzip bash`.

![Settings](docs/settings.png)

## What gets downloaded

Fetched on first run into `data/`:

- Skeuse's own tools, overlay, and kernel patches from the [Skeuse release](https://github.com/KiwiOnGit/Skeuse/releases) — Skeuse's own files plus binary patches applied to the firmware you download.
- Apple firmware (iOS 15.8.8, iOS 10.2.1, and your chosen legacy target such as iOS 6.1.4 or iOS 7.1.2) straight from Apple's servers.
- `turdus_merula` (`sep.lol`) for the restore and tethered boot, and Legacy iOS Kit (LukeZGD, GPLv3), of which only its SSH ramdisk is used to copy activation files.
- Helper Python libraries, and Veteris if you leave it ticked.

## Notes

- Setup erases the phone — back up any data important to you first.
- GPL-2.0-or-later. To cut a release: bump `VERSION` in `skeuse_installer/updater.py`, run `./make_release.sh`, and attach `skeuse-manager.tar.gz` and its `.sha256` to a GitHub release.

## Credits

- **[KiwiOnGit](https://github.com/KiwiOnGit)** — Maintainer
- **[erhoof](https://github.com/erhoof)** — Contributor (Skeuse PRs #3–#6: iOS 6 FSEvents RPC timeout, `launchd` log mask fix, A9 Metal `IOSurface` alignment, and workqueue QoS/overcommit translation)
- **[TJDownchurch](https://github.com/TJDownchurch)** — Contributor (PR #14: `/bin/launchctl` boot-args gate patch, `sshd` host key generation, and iOS 15 SSH ramdisk `mount_hfs` fix)
