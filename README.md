# Skeuse Manager

Skeuse Manager sets up and boots **[Skeuse](https://github.com/KiwiOnGit/Skeuse)** on the **iPhone SE (1st generation)**, **iPhone 6s** and **iPhone 6s Plus**. It runs on macOS and Linux.

| Device | iOS versions |
|---|---|
| iPhone SE (1st generation) | 6.1.4 and 7.1.2 |
| iPhone 6s | 6.1.4, and 7.1.2 (tested on one phone, see below) |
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

### iOS 7.1.2 on the iPhone 6s (tested on one phone)

Turn on **Settings → Enable beta images** to see the card, or build without a phone: `SKEUSE_DEVICE=6s SKEUSE_IOS=7 python3 skeuse_installer.py --build-only`.
**Experimental.** Made with the help of Claude Code and tested on one iPhone 6s (`n71`), December 29 and 30, 2026:

- **Works:** setup, screen, touch, rotation, compass, Wi-Fi, sound, vibration (Taptic Engine), battery level, lock and wake, about 25 minutes of sleep, front and rear camera. Bluetooth turns on and finds devices.
- **Doesn't work:** cellular, passcode (you can set one, but the lock screen ignores it), Touch ID.
- **Limits:** photos are grainy, because they are enlarged from 640x480. Videos are very large (about 5 GB a minute), because Skeuse's encoder doesn't compress.
- **Not tested:** the warning and shutdown when the battery is empty, Bluetooth pairing and audio, flash, microphone, headphones, and the `n71m` board.

That phone was installed with an earlier version and got the later fixes from a ramdisk. A new install has them from the start: a fresh install on the same phone on December 31, 2026 finished without errors, and the phone started and activated.

The Skeuse release has no 6s files for iOS 7, so they are in `skeuse_installer/ios7_6s/`:

- `skeuse-kernel-ios7-n71.delta` / `-n71m.delta`: the release's `skeuse-kernel-ios7.delta` put through its `tools/port_kernel_n71.py`, unchanged. The same tool turns `skeuse-kernel.delta` into the published iOS 6 `skeuse-kernel-n71*.delta`, byte for byte.
- `port_rootfs.py`: the 6s's MobileGestalt ids, touch, Wi-Fi and Bluetooth files, and the screen size. It also adds graphics files (from the 6s's own iOS 10.2.1) and a link that the v1.3.1 iOS 7 overlay leaves out, and turns off `sandboxd`, which crashes every 10 seconds.
- `skeuse_align7.dylib`: gives the A9 graphics driver an aligned copy of pictures it would otherwise abort on. The method is from Pavel Bibichenko's iOS 6 version (`skeuse_iosurface_align.c` in Skeuse).
- `skeuse_zoom7.dylib`: iOS 7.1.2 has no 375x667 screen, so the phone reports 320x568 and the display hardware enlarges the picture. The method is from yourlifesick233's iOS 6 version ([Skeuse #21](https://github.com/KiwiOnGit/Skeuse/pull/21)). An external display is reported as 640x1136 too.
- `skeuse_vibe7.dylib`: plays iOS 7's vibration patterns on the 6s's Taptic Engine. How the engine is driven is from yourlifesick233's iOS 6 version ([Skeuse #21](https://github.com/KiwiOnGit/Skeuse/pull/21)). `/private/var/mobile/Media/skeuse_vibe.txt` can set the strength, from 0 to 0.73 (0.5 without the file).
- `skeuse_batt7`: reads the battery level through the iOS 10 kernel. iOS 7's own reader times out there and leaves the level at 100% until the phone turns off, so the installer removes it.
- `H6ISP.mediacapture`: Skeuse's iOS 6 camera plug-in with `h6isp_ios7_6s.patch`. The iOS 7 one records 16:9 video with a slow-motion sensor mode that sees only the middle half of the picture; this one uses the mode iOS 10 uses for normal video. It also doesn't turn the rear camera's picture 180° like on the SE. Its full-resolution photo mode is off: with it on, the preview had green lines and the phone froze.
- `build.sh`: rebuilds the three libraries, the battery program (after testing it on the Mac) and the camera plug-in.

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
