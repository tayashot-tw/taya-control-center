# TAYA Monitor Android App (v6.1.3)

Native Android monitoring and remote control client for the TAYA NAS Gateway.

## Features
- Native mining start/stop controls and live miner/GPU/schedule status.
- PearlHash pool statistics, balance, and NAS UPS electricity estimate overview.
- Direct entry to the neural trading dashboard (`/_taya/fly`), end-to-end encrypted mobile credential broker (`/_taya/control`), and companion TAK user registration/admin review portal (`/_taya/review/start` → [`tayashot-tw/OpenTAKServer-Docker`](https://github.com/tayashot-tw/OpenTAKServer-Docker) `/admin/monitor-sso`).
- Strict origin allowlisting (`PortalOrigins.java`) and OpenTAKServer admin + MFA session authentication.

## Configuration Before Building
Update the placeholder origins to match your own NAS gateway deployment:
1. `app/src/main/java/tw/taya/edgeaiportal/MainActivity.java`: replace `ORIGIN` (`https://monitor.example.com`).
2. `app/src/main/java/tw/taya/edgeaiportal/PortalOrigins.java`: replace `monitor.example.com` and `review.example.com`.

## Build Requirements
- **JDK 17**
- **Android SDK Platform 35** (`compileSdk 35`, `targetSdk 35`, `minSdk 26`)
- **Gradle 8.13+**
- **ASCII build path recommended on Windows** (Android `aapt`/AGP may fail under non-ASCII directory names).

## Build & Lint
```bash
gradle assembleDebug lintDebug
```

> **Signing Notice**: No `.keystore` or `.jks` signing keys are included in this repository. Configure your own release signing key when distributing APKs.
