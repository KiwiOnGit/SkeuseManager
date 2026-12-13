# Skeuse Manager

Guided setup and boot manager for Skeuse (iOS 6 on iPhone SE 1st gen). macOS and Linux, no admin rights.

    ./launch.sh          # or open "Skeuse Manager.app" on macOS

Everything it needs is downloaded at run time into `data/`: turdus_merula (sep.lol), the iOS 15.8.8, 10.2.1 (build base) and 6.1.4 IPSWs (Apple),
helper Python libraries, and Legacy iOS Kit (LukeZGD, GPLv3, https://github.com/LukeZGD/Legacy-iOS-Kit), of which only
its SSH ramdisk mode is used to copy the activation files off the phone. None of it is shipped in this repository.

Linux: needs `usbmuxd` running, plus `curl xxd zip unzip bash`. A one-time USB permission rule is installed through the
system's own password dialog if needed.
