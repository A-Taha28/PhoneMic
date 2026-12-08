# PhoneMic v1.4.4 — Release Notes

**Target Version:** `v1.4.4` (Tag: `v1.4.4`)  
**Release Title:** `PhoneMic v1.4.4 — Cross-Platform Voice Chat, Platform Icons & UI Polish`  
**Repository:** `https://github.com/A-Taha28/PhoneMic`

---

## What's New in v1.4.4

### Voice Chat Across All 4 Platforms (Android, Windows, Linux & Termux)
* **Windows & Linux Voice Chat Tab**: Host or join multi-device LAN Voice Chat rooms (`UDP 5002`) directly inside `PhoneMicReceiver` with per-peer volume, mute, host kick, room visibility toggle, and device platform badges (**Android**, **Linux**, **Windows**, **Termux**).
* **Streamlined Android Voice Chat Room**: Compact 3-section Room layout with Home-tab mic takeover while in a room, integrated Status telemetry, adaptive landscape layout, and per-user volume/mute/kick controls.
* **Termux CLI (`phonemic voicechat` / `phonemic vc`)**: Compatible LAN Voice Chat rooms synced with updated repository URLs for `phonemic update`.

### Stability & Release Readiness
* **Flicker-Free Connected Devices**: Fixed widget recreation flicker in `PhoneMicReceiver` when active devices update and stabilized active-speaker noise-floor gating and speaker unmute state sync.
* **Cross-Platform Version & URL Sync**: Synchronized `v1.4.4` (`versionCode 8` on Android) and updated all clone, release-download, PKGBUILD, and self-updater URLs to `https://github.com/A-Taha28/PhoneMic`.

---

## Release Assets
* `PhoneMic-debug.apk` — Android companion application (`v1.4.4`, Build `8`)
* `PhoneMic-Termux-CLI.tar.gz` — Zero-`pip` Termux CLI (`phonemic v1.4.4`)
* `PhoneMicReceiver-Windows.zip` — Windows `PhoneMicReceiver.exe`, `phonemic_cli.py`, and `fix_firewall.bat`
* `PhoneMicReceiver-Linux.tar.gz` — Linux `PhoneMicReceiver`, `phonemic_cli.py`, `setup_linux.sh`, `start_receiver.sh`, and `linux/PKGBUILD`
