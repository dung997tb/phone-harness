# BetterMirroring for Windows

[Downloads](../README.md#downloads) · [macOS setup](../mac/README.md)

The experimental Windows build uses the receiver included with Phone Harness.
It reads the screen over AirPlay and sends touch and keyboard input over
Bluetooth. Use a trusted Wi-Fi network and the same iPhone for both connections.

## Phone Harness for Windows

Install Google Chrome and run the [x64 installer](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring-Setup.exe).
The installer is unsigned, so Windows may show a publisher warning.
Open **BetterMirroring** from Start. The installer includes Python.

If you already have the Phone Harness CLI, you can also open the preview from PowerShell

    phone-harness iphone preview

Use this command on its own. Stop any other local receiver first. The preview
uses the same receiver dependencies as `iphone start` and keeps the phone
out of CLI and agent sessions.

1. Click **Connect iPhone** to start AirPlay and Bluetooth. On the same
   trusted Wi-Fi, open Control Center on your unlocked iPhone.
   Tap **Screen Mirroring** and select **Phone Harness 1** with the PC name.
   If prompted, click **Show AirPlay code** in the window.
2. For control, the PC needs Bluetooth LE peripheral support. Connect that
   same iPhone to the PC in **Settings > Bluetooth**.
   Confirm matching codes if asked. Keep it upright with **Settings >
   Accessibility > Zoom** on at 1×.
3. Click the picture or **Enable Control** and confirm both connections
   use the same iPhone. Click to tap, drag to swipe, or select a text field
   and type using a US English keyboard. Click the Home bar or **Home** to
   return to the Home screen.

**Stop Control**, Esc and switching windows release input while video continues.
The red power button (**Stop Session**) ends that phone's session. **Start Again** starts a fresh session in
the same window. The standalone preview has no session countdown. Stop the
session or close the window when finished. The separate `iphone start`
command retains its ten-minute limit.

Click the gear or press `Ctrl+,` to open **Settings** and the illustrated **Setup** guide.
**Preferences** saves your appearance setting on this PC. The Windows preview
always runs muted and ignores audio choices saved by earlier versions.

### Local iPhone tabs (experimental)

1. Click **+** to add another tab. Click **Connect iPhone**
   in each pane you want to use. Each has its own muted AirPlay receiver.
2. On each iPhone, choose the matching numbered receiver in Screen Mirroring.
3. For control, connect the phone to the PC over Bluetooth. In the pane,
   click the picture or **Choose Phone**. Select the Bluetooth target,
   verify that it matches the picture and click **Enable Control**. When
   names look alike, connect the phones one at a time and save each by name.

Use the four-square **Grid** button to see the phones together. Click a
controlled picture to interact with it. A green outline marks the phone
receiving keyboard input. Click a view-only picture, **Open**, or a tab to
see that phone with its full controls. Switching views leaves the streams
running. Click **×** to close a tab and confirm if it has an active session.
Closing the last tab returns to setup. Closing the app ends all sessions.

Bluetooth uses one PC accessory. Each connection can control only one
phone at a time. **Stop Control** releases an unsaved target for use in
another tab. A saved target stays reserved until that session ends.
Simultaneous control depends on the Bluetooth adapter. Leave additional
phones in view-only mode if it drops connections. The CLI remains single-phone.

### Saved phones

Click **Save Phone** below a live picture or in **Devices**. Give it a
unique name. The app stores that name and, once control is confirmed, a
fingerprint of the Bluetooth connection in
`%LOCALAPPDATA%\phone-harness\windows-devices.json`. It never saves the AirPlay
code or an input grant. The list button opens **Devices**. **Setup** shows
previous use and **Now** shows the current state of viewing and control.
**Open** focuses a running tab. **Reconnect** starts
a new receiver for a saved phone. Choose it on the phone in Screen Mirroring
and confirm control again. If the saved Bluetooth connection is missing,
the picture can still be viewed. You can also select a saved Bluetooth
target on the welcome screen or choose one after connecting.

Use **Rename** to update a label. To forget a phone, stop its session and
choose **Remove**. This leaves its Windows Bluetooth pairing intact. If the
pairing changes, remove the old entry and save the new one.

### Diagnose an unexpected disconnect

The desktop app keeps short lifecycle records in
`%LOCALAPPDATA%\phone-harness\preview.log` with one previous file at 64 KiB.
It records UTC timestamps, session numbers, lifecycle events, process exit
codes, elapsed time and numeric counters.
It excludes screen and audio content, input, pairing codes and device names.
The CLI launcher saves the last nonzero receiver exit code in
`preview-last-exit.log` in the same folder. A code indicates an abnormal
exit, which can also happen if the receiver fails to start.

If AirPlay disconnects, click **Start Again** and reconnect on your iPhone.
Control requires a fresh confirmation. A static screen can go quiet for
over a minute. If the window says **Waiting for video**, unlock your phone
and check Screen Mirroring.

### Check a video that appears frozen

The preview accepts real-time AirPlay audio and discards it without playing
or recording it. The separate CLI receiver is unchanged.

For a local playback check, set `$env:PHONE_HARNESS_PREVIEW_STATS = "1"`
in PowerShell before starting the preview. Remove it afterwards with
`Remove-Item Env:PHONE_HARNESS_PREVIEW_STATS`. The terminal reports cumulative
frames decoded by Windows, frames drawn in Chrome, decoder errors and incoming
audio packet counts every three seconds while video is active. Identical
frames and silent audio can still advance these counters.

Check the same clip on the iPhone and in Chrome. If both freeze, stop
mirroring and check playback on the phone again. If only Chrome freezes,
note whether each frame counter advances during the stall.

## Connect for CLI use

While connected in CLI mode, programs running as your Windows user can read
the screen and send input. The control endpoint listens only on this PC.

Run `phone-harness doctor ios` in Windows PowerShell. If the iPhone is
connected, skip to **Use Phone Harness**. Otherwise check the Windows OCR
and Bluetooth results. Install a Windows OCR language if needed. Turn on
Bluetooth and check that the adapter supports LE peripheral mode.

Start the receiver and leave it running. The first run needs internet
access for uv to install the receiver dependencies.

    phone-harness iphone start

1. In iPhone Settings > Bluetooth, select this PC. Confirm the matching
   codes if asked. Skip this step if the PC is already connected.
2. Open Control Center > Screen Mirroring. Select **Phone Harness** with
   the PC name. Enter the code from the terminal only if asked.
3. Keep the iPhone upright and unlocked. For taps and drags, turn on
   Settings > Accessibility > Zoom and keep the view at 1×. If the screen
   enlarges, double-tap with three fingers. Wait for **Ready** in the terminal.

## Use Phone Harness

In a second PowerShell window, run a read-only check. The platform override
limits this shell to the personal iPhone even if a cloud phone is attached.

    $env:PHONE_HARNESS_PLATFORM = "ios"
    phone-harness doctor ios
    'print(connection_state(), ensure_device()["w"])' | phone-harness

Watch the iPhone for live changes. To see the current frame on Windows,
use the same shell. This saves a PNG in the temporary folder and opens it
in your image viewer. Remove the PNG when you finish.

    'import os; os.startfile(screenshot())' | phone-harness

Use a US English keyboard layout. To make the personal iPhone the default
for future shells, run `phone-harness config set platform ios`.

## Local viewer protocol

A local client can upgrade `GET /sessions/{id}/live` on the receiver's
loopback port to a WebSocket. Use the same session bearer header as
`/op`. Only one viewer can connect. Keep the credential on the host.
The receiver rejects requests with a browser Origin header.

Connect the viewer before starting Screen Mirroring to catch the first
keyframe. After Bluetooth connects, look for `wireless-viewer.json` in
the same directory as `wireless-session.json`. The receiver moves the
grant to `wireless-session.json` when the screen is available. Check both
paths when connecting. Wait for `ready` before sending any input.

After the JSON `ready` message, each binary message contains one flag byte
(1 for a keyframe, 0 for a delta) and one Annex B H.264 access unit. The
receiver forwards native H.264. A connected viewer gets the initial
burst in small batches. For a viewer that connects just after video
starts, the receiver can supply up to 12 packets from the first 250 ms,
limited to 2 MiB. If the viewer joins later between keyframes or falls
behind, the receiver encodes the latest picture until the next native
keyframe.
Send `{"type":"resync"}` if the decoder needs a fresh keyframe.

For direct touch, send JSON like
`{"type":"touch","phase":"down","x":120,"y":300,"width":498,"height":1080}`.
Use the actual portrait frame dimensions. Follow with `move` and `up`.
Keep one move in flight and send the latest point when its `ack` arrives.
Send `up` promptly. Use `{"type":"release"}` on blur. A disconnect or
five seconds of inactivity also releases contact. Keyboard events use
`{"type":"key","key":"a","modifiers":0}` with a USB HID modifier mask.
On `rejected`, abandon that gesture. CLI writes pause during live contact.

## Disconnect

Press Ctrl+C in the receiver terminal or stop Screen Mirroring. The receiver
also stops after ten minutes. Bluetooth pairing stays in Windows.

The receiver holds video in memory and discards it on disconnect.
It does not start a cloud session.
