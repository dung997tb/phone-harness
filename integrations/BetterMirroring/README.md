<p align="center">
  <a href="../../README.md#bettermirroring">
    <img src="https://raw.githubusercontent.com/phone-harness/phone-harness/082c4ae88648f95c841de6dbd4404053f966d2f9/assets/bettermirroring/header.svg" alt="BetterMirroring by Phone Harness" width="720">
  </a>
  <br>
  Mirror your iPhone on Mac, Windows or Linux.
</p>

<div id="downloads" align="center">

[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-macos.svg" width="22%" height="48" alt="Download BetterMirroring for macOS">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.dmg)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-windows.svg" width="22%" height="48" alt="Download BetterMirroring for Windows">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring-Setup.exe)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-linux.svg" width="22%" height="48" alt="Download BetterMirroring for Linux">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.AppImage)

</div>

<p align="center">
  <strong>Click, swipe and type</strong> from your computer.<br>
  No Developer Mode or iPhone app required.
</p>

<p align="center">
  <img src="../../assets/bettermirroring.svg" width="100%" alt="AirPlay mirrors your iPhone screen to your computer. Bluetooth sends clicks, swipes and typing back to the phone.">
</p>

## Install

- **[Mac](mac/README.md) · Apple Silicon** — Open the DMG and drag BetterMirroring to Applications.
- **[Windows](windows/README.md) · x64** — Install Chrome, then run `BetterMirroring-Setup.exe`.
- **[Linux](linux/README.md) · x64** — Install Chromium or Chrome, then run `chmod +x BetterMirroring.AppImage` and `./BetterMirroring.AppImage`.

macOS may block the unnotarized app. Windows may flag the unsigned installer.
[Checksums](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring-SHA256SUMS.txt) · [Build from source](release/README.md)

## Setup

1. Connect both devices to the same trusted Wi-Fi. Click **Connect iPhone**.
   On your iPhone, select the matching receiver in **Control Center → Screen Mirroring**.
2. **Pair the same iPhone** for control. On [Mac](mac/README.md#set-up-your-iphone), click **Pair for Control → Start Pairing** and use
   **AssistiveTouch → Devices → Bluetooth Devices**. On Windows or Linux, use **Settings → Bluetooth**. Confirm only matching codes.
3. Turn on **Accessibility → Zoom at 1×**. Hold the iPhone upright, check the receiver and click **Enable Control**.

**Agent control** uses `phone-harness iphone start` on [Windows](windows/README.md#connect-for-cli-use) and [Linux](linux/README.md#cli-access) with the preview closed.
Mac agents use Apple’s iPhone Mirroring.

## Availability

- **Mac and Windows** support multiple iPhones. Mac also supports [cloud phones](mac/README.md#cloud-phones).
- **Windows and Linux** are experimental. [Windows was tested on a real iPhone](https://github.com/phone-harness/phone-harness/pull/260). Linux supports one iPhone and still needs physical testing.
- **EU** mirroring should work with [AirPlay](https://support.apple.com/en-ie/102661). We haven’t verified it in the EU.

<details>
<summary>Source launchers for CLI setup</summary>

These ZIPs require [uv](https://docs.astral.sh/uv/). Unzip the
[Mac](downloads/BetterMirroring-macOS.zip?raw=1),
[Windows](downloads/BetterMirroring-Windows.zip?raw=1) or
[Linux](downloads/BetterMirroring-Linux.zip?raw=1) launcher.
[Run from source](release/README.md#source-launchers)

</details>
