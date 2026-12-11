# PhoneMic v1.4.5 — Release Notes

**Target Version:** `v1.4.5` (Tag: `v1.4.5`)  
**Release Title:** `PhoneMic v1.4.5 — R8 Distribution Build, Compose UI Performance & Security Hardening`  
**Repository:** `https://github.com/A-Taha28/PhoneMic`

---

## What's New in v1.4.5

### Android Performance & Optimized APK Packaging (`v1.4.5`, Build `9`)
* **R8-Minified Distribution APK**: Added a non-debuggable, R8-minified, and resource-shrunk `distribution` build (`PhoneMic-debug.apk` shrunk from ~20.8 MB to ~2.99 MB) signed with the existing key so current installs update seamlessly without reinstalling.
* **Lower Recompositions & Better Lifecycle Handling**: Isolated fast-ticking stream timers, telemetry, and Voice Chat summaries into dedicated leaf composables and `@Immutable` models, replaced `collectAsState()` with `collectAsStateWithLifecycle()`, upgraded Compose BOM to `2025.12.00`, and removed unused large drawable assets.

### Security & Stability Hardening (Android, PC Receiver & Termux CLI)
* **Voice Chat & Control Protocol Hardening**: Hardened Voice Chat RX packet parsing against malformed payloads, verified source address and room context on client `LEAVE` handling, reset reused UDP `DatagramPacket` lengths across control/discovery loops, and hardened PC/Termux reliability without altering existing wire compatibility.
* **Cross-Platform Version Sync**: Synchronized `v1.4.5` across Android (`versionCode 9`), Termux CLI (`phonemic v1.4.5`), standalone `phonemic_cli.py`, and Windows/Linux `PhoneMicReceiver`.

---

## Release Assets
* `PhoneMic-debug.apk` — Optimized, non-debuggable Android companion application (`v1.4.5`, Build `9`)
* `PhoneMic-Termux-CLI.tar.gz` — Zero-`pip` Termux CLI (`phonemic v1.4.5`)
* `PhoneMicReceiver-Windows.zip` — Windows `PhoneMicReceiver.exe`, `phonemic_cli.py`, and `fix_firewall.bat`
* `PhoneMicReceiver-Linux.tar.gz` — Linux `PhoneMicReceiver`, `phonemic_cli.py`, `setup_linux.sh`, `start_receiver.sh`, and `linux/PKGBUILD`
