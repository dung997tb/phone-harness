# BetterMirroring on Linux

[Downloads](../README.md#downloads)

Mirror one unlocked iPhone in Chromium or Chrome. Video is muted. Optional
Bluetooth input supports taps, continuous swipes, dragging, typing and Home.
The preview runs independently of a Phone Harness CLI session.

## Requirements

- A Linux computer and an iPhone on the same trusted network. AirPlay needs
  local discovery (mDNS) and a route back to the receiver. Client isolation,
  a VPN or the wrong default network interface can prevent discovery.
- The [x64 AppImage](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.AppImage) or
  [a source launcher](../release/README.md#source-launchers) for other architectures.
  The AppImage includes Python and was built on Ubuntu 22.04.
- A browser with WebCodecs and H.264 decoding. The browser can run on the
  Linux desktop or on another computer through an SSH tunnel.
- For input, a powered LE peripheral adapter, BlueZ with a system D-Bus,
  GATT, a free advertising slot, encrypted per-device `AcquireNotify` support
  and a pairing agent. Run as a regular user with registration permission.
  A remote browser cannot accept Linux system pairing dialogs.

## Preview

1. Run `chmod +x BetterMirroring.AppImage` once and open `./BetterMirroring.AppImage`.
   Without FUSE use `./BetterMirroring.AppImage --appimage-extract-and-run`.
   You can also run `phone-harness iphone preview` with the CLI.
   Click **Connect iPhone**. An idle
   window has no AirPlay listener or Bluetooth advertisement.
2. On the unlocked iPhone, open **Control Center → Screen Mirroring**.
   Select the exact numbered receiver shown. Use **Show AirPlay code** if prompted.
   Viewing works without a Bluetooth adapter.
3. For control, pair **the same phone** with the advertised Linux name in
   **Settings → Bluetooth**. Confirm matching codes on both sides. For a new
   assistive device, try **Settings → Accessibility → Touch → AssistiveTouch
   → Devices → Bluetooth Devices**. Turn on **Accessibility → Zoom** at 1×
   and keep the phone upright.
4. Check the mirrored screen and Bluetooth target before clicking **Enable
   Control**. The receiver cannot prove the two connections are the same
   physical phone. Press Esc to release input. **Stop Session** releases the
   picture, connections and input grant. Bluetooth pairing may persist.

Try a short Home bar click and a separate manual swipe. Check tap alignment,
typing in an empty field and drag release. Stop mirroring during a gesture.
Control should stop and require a fresh confirmation after reconnecting.

## Remote preview on a Pi or another Linux host

The host must already be booted, reachable and running an authorized SSH
service. It must share a LAN with the iPhone even if the laptop uses a USB
network link. On the host, run `./BetterMirroring.AppImage --no-browser` (x64)
or `sh BetterMirroring-Linux.sh --no-browser` (source launcher)
or `phone-harness iphone preview --no-browser`.
Use the printed port in **both** positions below. In another terminal on
the viewing computer, run

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:PORT:127.0.0.1:PORT user@host
```

Within five minutes, open the private URL printed on the host, including
its fragment, in one browser window. Keep it private. Closing the window
ends the preview. Close the SSH forward with Ctrl+C. The listener always
binds to loopback. This displays BetterMirroring only. Sharing the entire
Linux desktop requires a separate desktop-sharing service.

On Raspberry Pi, test video and control separately. A paired device can
appear connected without subscribing to encrypted keyboard and touch
reports. In that case the preview stays view-only. Pi control still needs hardware verification.

## CLI access

Close the preview. Use `phone-harness iphone start` for a separate ten-minute
session. This explicitly enables local tool access after Bluetooth keyboard,
touch and live video are ready. Only connect the intended phone. Programs
running as your user can read and control it. Keep the temporary file under
`${XDG_STATE_HOME:-$HOME/.local/state}/phone-harness` private. Use Ctrl+C
or stop mirroring to revoke access.

Run `phone-harness doctor ios` to check the session. Without a session it
also checks local OCR and BlueZ without advertising. Select the phone with
`PHONE_HARNESS_PLATFORM=ios` for CLI calls. Android remains the Linux default.
The CLI uses in-memory English Tesseract OCR and assumes a US keyboard layout.

## Offline tests

From the checkout, with the receiver dependencies already available, run

```sh
python -B -m unittest discover -s wireless_iphone -t tests
python -B -m unittest discover -s tests -p test_iphone_routing.py
```

Tests exercise generated H.264 frames, real OCR, loopback HTTP/WebSocket
sessions, and a private D-Bus with simulated BlueZ peers. Bluetooth fixtures
require `dbus-daemon`. These checks cannot verify real iOS behavior.
