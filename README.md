# Skeuse Manager

Skeuse Manager sets up and boots **[Skeuse](https://github.com/KiwiOnGit/Skeuse)** on the **iPhone SE (1st generation)**, **iPhone 6s** and **iPhone 6s Plus**. It runs on macOS and Linux.

| Device | iOS versions |
|---|---|
| iPhone SE (1st generation) | 6.1.4 and 7.1.2 |
| iPhone 6s | 6.1.4 |
| iPhone 6s Plus | 6.1.4 |

On the iPhone 6s, iOS 6.1.4 has been tested on the Samsung A9 model (`N71AP`). The TSMC model (`N71mAP`) is untested. Cellular doesn't work. On the iPhone 6s Plus, iOS 6.1.4 has been tested on the Samsung A9 model (`N66AP`). The TSMC model (`N66mAP`) is untested. Cellular doesn't work.

## What it does

- **Sets up the phone.** Lets you pick a supported legacy iOS version, downloads Apple's firmware, applies the Skeuse release, restores the phone, and starts it. Everything on the phone is erased.
- **Boots it.** Skeuse starts through your computer (a tethered boot) every time the phone is powered off or restarts. The **"Boot my phone"** button reuses the files saved during setup; nothing is erased.
- **Optional apps.** Veteris, an App Store workaround, is downloaded from its author's repo and installed with AppSync Unified.
- **Stays current.** Checks this repository's releases and updates itself automatically (can be turned off in Settings).

## Run it

```bash
./launch.sh          # or open "Skeuse Manager.app" on macOS
```

It uses your system Python if it has Tk; otherwise it fetches a private one. You need one of the phones listed above, a good USB cable, about 15 GB free (25 GB on Linux while the image is built), and an internet connection. Linux needs `usbmuxd` running plus `curl xxd zip unzip bash`.

![Settings](docs/settings.png)

### iPhone 6s display

Leave **Full-Screen Apps** on during setup to fill the display, or turn it off for the original iOS 6 layout with black borders. You can change this later in **Settings → Skeuse**. Quit and reopen apps or tap **Respring** to apply the change.

### Building for iPhone 6s

Use macOS for the full 6s build. Set `SKEUSE_REPO` to a Skeuse checkout containing `tools/port_rootfs_6s.py`. If the release lacks the 6s kernel patches, set `SKEUSE_6S_DELTAS` to the directory containing `skeuse-kernel-n71.delta` and `skeuse-kernel-n71m.delta`. In-place updates are unavailable on the 6s.

### Building for iPhone 6s Plus

Same as the 6s, with `SKEUSE_DEVICE=6splus` and a checkout that also has `tools/port_rootfs_6splus.py`. The 6s Plus kernelcaches (`n66` / `n66m`, from `iPhone_5.5_10.2.1_14D27_Restore.ipsw`) are patched by the same `skeuse-kernel-n71.delta` / `skeuse-kernel-n71m.delta` files, so nothing extra is needed in the release.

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
