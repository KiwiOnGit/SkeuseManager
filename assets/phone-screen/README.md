# Skeuse graphics on the phone

Used by `skeuse_installer/screen.py` during an install.

- **Restores (iOS 10.3.3 and iOS 6):** Apple's restore program draws `applelogo@Nx.tga` from its ramdisk.
  Manager restores a temporary copy of the IPSW with our logo in that ramdisk. Apple's download is not changed.
- **Data step (SSH ramdisk):** `skscreen` draws the `*.bgra.gz` screens with a progress bar.

`skscreen` is built from `skscreen.c` with `build.sh` (macOS); its display setup follows
[n0ir](https://github.com/Dani-error/n0ir) (GPL-2.0-or-later). The pictures come from `make_assets.py`.
No Apple files are stored here.

If any of this fails, the install carries on without graphics.
