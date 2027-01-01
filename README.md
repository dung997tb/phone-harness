<div align="center">
  <a href="https://phone-harness.com?utm_source=github&utm_medium=readme&utm_campaign=header">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/logo-animated-dark.svg?v=6f742c0">
      <img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/logo-animated.svg?v=6f742c0" alt="phone-harness" width="560">
    </picture>
  </a>
  <br>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/tagline-dark.svg?v=6f742c0">
    <img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/tagline.svg?v=6f742c0" width="600" height="48" alt="Let your agent use your phone.">
  </picture>
</div>

---

<p>
  <a href="https://phone-harness.com/docs?utm_source=github&utm_medium=readme&utm_campaign=button-docs"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-docs-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-docs.svg?v=6f742c0" width="98" height="40" align="top" alt="Docs"></picture></a>
  <a href="https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=button-cloud"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-cloud-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-cloud.svg?v=6f742c0" width="104" height="40" align="top" alt="Phone Harness Cloud"></picture></a>
  <a href="https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=callout"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/callout-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/callout.svg?v=6f742c0" width="230" height="40" align="top" alt="Try your own cloud Android phone for free!"></picture></a>
  <a href="https://discord.gg/HHuVTPVRc4"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-discord-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-discord.svg?v=6f742c0" width="32" height="40" align="right" alt="Discord"></picture></a><a href="https://www.linkedin.com/company/phone-harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-linkedin-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-linkedin.svg?v=6f742c0" width="32" height="40" align="right" alt="LinkedIn"></picture></a><a href="https://github.com/phone-harness/phone-harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-github-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-github.svg?v=6f742c0" width="32" height="40" align="right" alt="GitHub"></picture></a><a href="https://x.com/phone_harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-x-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-x.svg?v=6f742c0" width="32" height="40" align="right" alt="X"></picture></a>
</p>

---

English | [Tiếng Việt](README.vi.md)

Enable Claude Code, Codex, or any agent to use your real phone. The agent can
scroll, tap, type, and read your phone with no jailbreak, no Xcode, and nothing
installed on the phone.

> **Your iPhone** on Mac, Windows or Linux. Windows and Linux use BetterMirroring (experimental). <br/>
> **Android** over adb from macOS, Linux or Windows <br/>
> **Phone Harness Cloud** phone: an Android over adb, or an iPhone over HTTPS

```
  ● agent: wants to open Weather
  │
  ● find_text("Weather") → (400, 468)
  │
  ● tap(400, 468) → reads the screen → forecast is up
  ✓ done
```

Try [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=cloud) → Hosted iPhones and Androids with stealth, real numbers, 2FA, and unlimited devices

Try [<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/main/integrations/BetterMirroring/mac/icon.svg" width="24" align="absmiddle" alt=""> **BetterMirroring**](#bettermirroring) → Mirror and control your own iPhone on Mac, Windows or Linux.

Get started by sending the [setup prompt](https://phone-harness.com?utm_source=github&utm_medium=readme&utm_campaign=setup-prompt) to your
coding agent.

## Demo

**Task:** "Buy me a Waymo to Delah Coffee from my current location."

<img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/demo-waymo.gif?v=6f742c0" width="100%" alt="An agent orders a Waymo to Delah Coffee on a real iPhone through phone-harness">

## Setup

For the CLI, send this setup prompt to your agent (Claude Code, Codex, Grok Bot, and more):

```text
Install or upgrade phone-harness to the latest stable version with uv using Python 3.12, register the skill from `phone-harness skill`, then read https://github.com/phone-harness/phone-harness/blob/main/onboarding.md and walk me through it. Follow https://github.com/phone-harness/phone-harness/blob/main/install.md if setup or connection fails.
```

Choose **your own iPhone** on Mac, Windows or Linux. On Windows and Linux,
the agent asks before downloading and starting BetterMirroring. On Mac,
the agent uses Apple’s iPhone Mirroring and offers BetterMirroring for
manual control. You can skip that download.

| Phone | Needs |
| --- | --- |
| **iPhone on Mac** | macOS 15+, iPhone Mirroring paired to an iOS 18+ iPhone, Accessibility and Screen Recording permission |
| **iPhone on Windows** (experimental) | [BetterMirroring for Windows](integrations/BetterMirroring/windows/README.md), Bluetooth LE peripheral support, Windows OCR and Zoom at 1× |
| **iPhone on Linux** (experimental) | [BetterMirroring for Linux](integrations/BetterMirroring/linux/README.md), AirPlay on a trusted LAN, BlueZ LE peripheral support and Zoom at 1× |
| **Android** | adb and USB debugging, on macOS, Linux or Windows |
| **Cloud Android / iPhone** | [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=setup-table) account; cloud Android also needs adb |

For a personal iPhone, run `phone-harness doctor ios` after choosing the
phone. On Windows and Linux the first check may download dependencies.
See [install.md](install.md) and [setup/](setup/) for details.

**MCP:** add `https://mcp.phone-harness.com/mcp` to any MCP client ([setup](https://github.com/phone-harness/mcp)). Cloud Android and iPhone only for now.

**Hermes Agent:** `hermes plugins install phone-harness/phone-harness/integrations/hermes`. See [integrations/hermes](integrations/hermes/README.md).

**OpenClaw:** `openclaw plugins install clawhub:phone-harness`. See [integrations/openclaw](integrations/openclaw/README.md).

## BetterMirroring

<div align="center">

[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-macos.svg" width="22%" height="48" alt="Download BetterMirroring for macOS">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.dmg)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-windows.svg" width="22%" height="48" alt="Download BetterMirroring for Windows">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring-Setup.exe)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-linux.svg" width="22%" height="48" alt="Download BetterMirroring for Linux">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.AppImage)

</div>

<p align="center">
  Mirror your iPhone over AirPlay. <strong>Click, swipe and type</strong> over Bluetooth.<br>
  No Developer Mode or iPhone app required.
</p>

<p align="center">
  <a href="integrations/BetterMirroring/README.md#downloads">
    <img src="https://raw.githubusercontent.com/phone-harness/phone-harness/50724148f615ecbee990e7bd3d0200eb8812641c/assets/bettermirroring.svg" width="100%" alt="An iPhone mirrors Weather to a laptop over AirPlay. A click on the laptop travels back to the iPhone over Bluetooth.">
  </a>
</p>

[Install BetterMirroring](integrations/BetterMirroring/README.md#install) on Apple Silicon Macs or x64 Windows and Linux.
Windows needs Chrome. Linux needs Chromium or Chrome.
[Build from source](integrations/BetterMirroring/release/README.md)

Mac and Windows support multiple iPhones in tabs or a grid. Linux supports one.
The Mac app also opens [cloud phones](integrations/BetterMirroring/mac/README.md#cloud-phones).
Windows and Linux builds are experimental. [EU and Linux availability](integrations/BetterMirroring/README.md#availability)

## Usage

```bash
phone-harness <<'PY'
open_app("Notes")
tap_text("New Note")
type_text("hello from the harness")
print([o["text"] for o in screen()][:10])
PY
```

Helpers are pre-imported; [helpers.py](src/phone_harness/helpers.py) has the full list. The agent saves its own helpers in `~/.phone-harness/agent-workspace`.

## Phone Harness Cloud

No phone on your desk, or need more than one? [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=cloud-section) hosts them for you:

- **Android phones** on demand: a fresh one per session, or a saved phone that keeps its apps and logins.
- **Dedicated real iPhones**, driven over HTTPS from any OS.
- **A live view** of the phone in your browser while the agent works.

```bash
phone-harness cloud login            # once: approve in your browser
phone-harness cloud ls               # phones on the account, and any live session
phone-harness cloud start            # cloud.phone if set, else a temporary Android; 15 min (--for 90s, 15m)
phone-harness cloud start ios        # the account's iPhone, when only one is listed
phone-harness <<'PY'
print(screenshot())
PY
phone-harness cloud stop             # ends the session; a saved Android is written back
```

The same helpers drive a cloud phone: an Android over adb, an iPhone over HTTPS. `cloud start` takes a phone's name or id from `cloud ls`, or `ios` / `android`; with none it starts a temporary Android. `phone-harness cloud` lists every command.

No cloud iPhone on the account yet, or need more of them? Reserve them with a $20 per phone refundable deposit. The command prints a quote, which is the authoritative figure, and a Stripe Checkout link. You pay in your browser, and that payment is what holds your place in the queue, which is in the order deposits were paid; the CLI never pays for you.

```bash
phone-harness cloud reserve --type iphone --plan monthly --qty 2 \
  --use-case "Testing our app on real iPhones" --open
phone-harness cloud reservations             # status, place in the queue, deposit, when it was paid
phone-harness cloud reservations cancel ID   # leave the queue; the deposit still held goes back to the card that paid
```

`--type` is `iphone` or `iphone-esim`, and `--plan` is `monthly` or `annual`. Reservations are for iPhones only (with or without eSIM). Cloud Android emulators are on the $20 plan and are not reserved. The plan starts when a phone is handed over; the deposit comes off its first bill and is then no longer refundable. An account can have five unpaid reservations an hour, and cancelling one does not free a place.

A cloud iPhone can also send and receive iMessages: iMessage only, no SMS. Phone Harness switches it on for each phone on request, free. Recipients see a message come from the phone's number when it has an eSIM, and otherwise from its Apple Account's email address.

```bash
phone-harness cloud imessage request                  # ask for iMessage on the account's iPhone
phone-harness cloud imessage setup                    # once it is on: pair the phone, once
phone-harness cloud imessage send ios +14155550123 "On my way"
phone-harness cloud imessage list                     # what it sent and received, newest first
phone-harness cloud imessage watch                    # each text that arrives, as one line of JSON
```

To receive texts, nothing has to be hosted: `watch` prints each message that arrives, once, as one line of JSON on stdout, and nothing else (notes and errors go to stderr). Each read waits on the API until a message arrives. `watch` is `list --follow --json`, and `phone-harness imessage watch` is short for `phone-harness cloud imessage watch`. It runs until Ctrl-C, or until what reads it goes away:

```bash
phone-harness imessage watch | head -n 1      # wait for the next text, print it, and end
```

A script reads the messages line by line:

```python
import json, subprocess

watch = subprocess.Popen(["phone-harness", "cloud", "imessage", "watch"], stdout=subprocess.PIPE, text=True)
for line in watch.stdout:               # one new message a line, as it arrives
    message = json.loads(line)
    print(message["from"], message["text"])
```

`list --follow` waits for new messages the same way and prints each once, as it arrives, in a table; with `--json`, stdout is JSON Lines, as from `watch`.

## How it works

Every phone sits behind the same helpers, so a script written for one runs on the others.

- **iPhone on Mac:** captures the iPhone Mirroring window, reads it with Apple's Vision OCR, and sends taps, swipes and typing as input events.
- **iPhone on Windows:** reads Screen Mirroring with Windows OCR and sends touch and keyboard input over Bluetooth. The same `ios` choice selects the receiver automatically.
- **iPhone on Linux** uses Screen Mirroring, local English OCR and BlueZ. Select `ios` for an active local CLI session. Android remains the default.
- **Android:** adb for screenshots and input, the accessibility tree for text. USB or Wi-Fi.
- **Cloud Android:** the same as Android, over adb to a hosted phone.
- **Cloud iPhone:** ops over HTTPS.

`phone-harness config set platform ios|android` picks the default phone. `phone-harness update` upgrades the CLI, and it prints one line when a new version is out (`PHONE_HARNESS_NO_UPDATE_CHECK=1` silences it).

## Limits

- Unlocking the iPhone pauses mirroring; a PIN-locked Android needs the user.
- OCR sees text, not icons. Unlabeled controls need a screenshot and a
  vision-capable model.
- No multi-touch, no camera or Face ID flows. DRM video renders black.
- Connecting the phone is always the user's job.

## Sponsor

phone-harness is free and maintained in my own time.
[Sponsoring](https://github.com/sponsors/ShawnPana) keeps it that way.
