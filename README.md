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
./launch.sh         # or ./skeuse: interactive terminal menu (default)
./launch.sh install # or run one command directly
./launch.sh boot    # start an installed phone
./launch.sh update  # update Skeuse, keeping your data
./launch.sh check   # check the phone's device key
./launch.sh report  # save a debug report
./launch.sh doctor  # check this computer
./launch.sh settings # configure beta images (such as iOS 7.1.2) and defaults
```

It defaults to the terminal CLI and needs no Tk (it uses your system Python 3.9–3.13, or fetches a private one automatically). You need one of the phones listed above, a good USB cable, about 15 GB free (25 GB on Linux while the image is built), and an internet connection. Linux needs `usbmuxd` running plus `curl xxd zip unzip bash`.

The tools' own output scrolls past as it arrives; the tool's progress (for example `  │ Uploading [=====>     ]  44%`) sits above a bar for the whole install. Ctrl-C asks the running step to stop safely (press it twice to force), and progress is saved in `data/state.json`, so running the same command again carries on where it stopped.

`--phone se|6s|6splus` picks the phone when it isn't connected or wasn't used last (default: the connected phone, or the one used last). To test experimental **iOS 7.1.2** on iPhone SE, turn on **Beta images (iOS 7.1.2)** in **Settings** (`./launch.sh settings` or from the menu), or pass `--ios 7` after enabling it.

> **Deprecated GUI:** The Tk window (`./launch.sh --gui`) is kept for compatibility only and receives no further updates.

### iPhone 6s display

Leave **Full-Screen Apps** on during setup to fill the display, or turn it off for the original iOS 6 layout with black borders. You can change this later in **Settings → Skeuse**. Quit and reopen apps or tap **Respring** to apply the change.

### Building for iPhone 6s

Use macOS for the full 6s build. The Skeuse release includes `tools/port_rootfs_6s.py` and the 6s kernel patches (`skeuse-kernel-n71.delta` / `skeuse-kernel-n71m.delta`). In-place updates are unavailable on the 6s.

### Building for iPhone 6s Plus

Same as the 6s, with `SKEUSE_DEVICE=6splus`; the release includes `tools/port_rootfs_6splus.py` too. The 6s Plus kernelcaches (`n66` / `n66m`, from `iPhone_5.5_10.2.1_14D27_Restore.ipsw`) are patched by the same `skeuse-kernel-n71.delta` / `skeuse-kernel-n71m.delta` files.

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
- **[erhoof](https://github.com/erhoof)** — Contributor (Skeuse: cellular support, SMS and mobile data, iOS 6 FSEvents RPC timeout, `launchd` log mask fix, A9 Metal `IOSurface` alignment, workqueue QoS/overcommit translation, rear camera autofocus and stills)
- **[nickshanks347](https://github.com/nickshanks347)** — Contributor (iPhone 6s support in Skeuse Manager and the Skeuse 6s port: kernel patches, camera, Bluetooth, microphone, full-screen apps)
- **[TJDownchurch](https://github.com/TJDownchurch)** — Contributor (Skeuse: Touch ID and passcode, touch recovery after wake, 60 fps OpenGL, faster H.264 decoder, AVWriter fix, `/bin/launchctl` boot-args gate patch, `sshd` host key generation, iOS 15 SSH ramdisk `mount_hfs` fix)

Thanks also to everyone who filed issues and sent logs: [AMOGUS01-ux](https://github.com/AMOGUS01-ux), [aqua96](https://github.com/aqua96), [Ayeris23](https://github.com/Ayeris23), [colaclscls](https://github.com/colaclscls), [dfrutos95](https://github.com/dfrutos95), [GeometryMan150](https://github.com/GeometryMan150), [godbot100](https://github.com/godbot100), [grizzogor](https://github.com/grizzogor), [ifrenchphone](https://github.com/ifrenchphone), [ironmjp](https://github.com/ironmjp), [Kanapek8](https://github.com/Kanapek8), [MTVEFN95](https://github.com/MTVEFN95), [ordinatuer-max](https://github.com/ordinatuer-max), [Qrty132](https://github.com/Qrty132), [tolikes](https://github.com/tolikes), [victorlobe](https://github.com/victorlobe), [zwbwhkkpv2-cyber](https://github.com/zwbwhkkpv2-cyber).

Third-party attributions are in [credits.md](https://github.com/KiwiOnGit/Skeuse/blob/main/credits.md) in the Skeuse repository.
