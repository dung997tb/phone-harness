# BetterMirroring for macOS

[Downloads](../README.md#downloads) · [Local iPhone](#set-up-your-iphone) · [Cloud phones](#cloud-phones) · [Tab shortcuts](#tab-shortcuts)

Mirror an iPhone over AirPlay and add Bluetooth control for clicks, swipes
and typing. Local mirroring is muted. You don’t need Developer Mode or an
app on the iPhone. You can also open cloud phones without pairing a device.

## Open BetterMirroring

On Apple Silicon, open the [disk image](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.dmg)
and drag **BetterMirroring** to Applications. If you already have a copy in
`~/Applications`, replace it there to avoid duplicates. The current build is
ad hoc signed and unnotarized. macOS may block it on first open.
For agent control the CLI uses Apple’s iPhone Mirroring.

To build the app from a checkout, install
[uv](https://docs.astral.sh/uv/) and run these commands from the repository root.

```sh
./integrations/BetterMirroring/mac/build.sh
open "$HOME/Applications/BetterMirroring.app"
```

The gear in the top bar opens **Settings**. Choose **System**, **Light** or
**Dark** in **Preferences**. The **Setup** tab has the illustrated iPhone guide.

## Set up your iPhone

### 1. Mirror your iPhone

Connect both devices to the same trusted Wi-Fi. Open **BetterMirroring** on
your Mac and click **Connect iPhone**. Allow Local Network access if asked.

On your unlocked iPhone, open **Control Center → Screen Mirroring**. Choose
**BetterMirroring** with the four characters shown in the Mac tab. Enter
the AirPlay code if asked. Mirroring is muted.

<img src="artwork/mirror.svg" width="340" alt="Screen Mirroring in Control Center and the matching BetterMirroring receiver">

For viewing only, you’re done. For a paired phone, open **Paired Devices…**,
select the iPhone you’re viewing and skip to step 3.

### 2. Pair a new iPhone

1. In this phone's tab, click **Pair for Control → Start Pairing**.
   Keep the illustrated guide open while you pair. Allow Bluetooth access on the Mac if asked.
2. On this iPhone, open **Settings → Accessibility → Touch → AssistiveTouch → Devices → Bluetooth Devices**.
3. **Tap your Mac's name.** Confirm the Bluetooth codes on both devices only if
   they match. If the Mac prompt is hidden, check behind BetterMirroring.
   Cancel if either code is missing or they differ.

<img src="artwork/bluetooth.svg" width="340" alt="Your Mac's name under Bluetooth Devices in AssistiveTouch">

### 3. Turn on Zoom for taps and swipes

On the iPhone, open **Settings → Accessibility → Zoom**. **Leave Zoom on at 1×**
for taps and swipes. If the screen enlarges, double-tap with three fingers.

<img src="artwork/zoom.svg" width="340" alt="Zoom enabled at 1× and the three-finger double-tap gesture">

### 4. Check the phone

Keep the iPhone upright. AirPlay supplies video and Bluetooth sends input.
BetterMirroring can’t match them automatically. On the iPhone selected for
control, check that **Screen Mirroring** shows the receiver in this tab.
Only then click **Enable Control** below the preview.

Click to tap, drag to swipe or type in a text field. **Home** goes to the
Home Screen. **Option–Delete** deletes a word in supported fields.
Paste uses the iPhone's clipboard.

## Save and reconnect

Click **Save Phone** and give the iPhone a name. **Devices** shows what
you’ve set up and what’s connected now. Saved names, setup history and
confirmed Bluetooth identifiers stay on this Mac. Removing a saved phone
leaves the system pairing intact.

| What happened | What to do |
| --- | --- |
| The iPhone went to sleep or stopped mirroring | Keep the tab open. At **Ready to reconnect**, unlock the phone and choose the same receiver in **Screen Mirroring**. Use the code shown in the tab if asked. |
| You stopped the receiver or closed its tab | Click **+ → Saved on this Mac → Reconnect** and choose the new receiver on the iPhone. |
| Video works but control is off | If needed, select the phone in **Paired Devices…**. Check the receiver on that iPhone and click **Enable Control**. |
| The phone was manually disconnected | Reconnect the Mac in **AssistiveTouch → Devices → Bluetooth Devices** on the iPhone. |
| The phone says **In use** | Stop control in the indicated tab first. |

**Stop Control** leaves video running. The **power button** stops the local
receiver. You can reuse its tab. Closing the window ends all local sessions.

## Cloud phones

1. Open **Settings → Account → Sign In with Browser**. Approve the request
   in the browser. Choose **Show one-time code** only if prompted.
2. Click **+** and choose an assigned iPhone or an Android phone. **Saved**
   Android keeps its data between sessions. **Temporary** starts fresh
   and discards its data when the session ends.
3. Choose **Open** for a running session. **Open all** opens the running
   sessions in your search results, skipping open tabs. **Start…** asks
   you to confirm the length before starting a new session.
4. Click or drag in the viewer. The bottom bar shows controls the phone
   supports. During startup, the app shows a queue position or time
   estimate when available.

**Closing a tab leaves the session running and it can still use credits.**
To end it for everyone, including scripts using that phone, click the
power button and confirm. **Reconnect** rejoins a running session without
extending it. If a saved phone’s session ended, you can confirm a new start.

**Settings → Cloud** sets the requested minutes for new sessions. Choose
**Use CLI default** to follow `cloud.minutes`. The service checks the length
and sets the deadline, including startup time. The CLI’s `cloud.max_minutes`
cap applies only to starts from the CLI.

### Account and privacy

BetterMirroring shares the CLI login when both use the same configuration
directory. **Settings → Account → Sign Out** signs out both on this Mac.
It disconnects cloud viewers and leaves local iPhones connected. Opening
a tab leaves the CLI’s selected phone unchanged. If you switch accounts
in the CLI, refresh the phone list. An environment API key takes priority
over browser sign-in.

Treat viewer links and sign-in codes as private. BetterMirroring opens the
hosted viewer directly in a temporary web view. It doesn’t save viewer links
with local devices. Cloud viewing in the Mac app is experimental. The
[public API](https://phone-harness.com/docs/openapi.json) documents the
owner viewer and limits supported embedding to the Phone Harness dashboard.

## Find a phone

Click **+** to search by name, platform, receiver code or cloud ID. Choose
**Open** under **Already open** to jump to a tab. Cloud tabs show the last
six characters of the device or saved profile ID. Temporary Android tabs
use the session ID. Hover over a shortened title for the full label.

## Multiple local iPhones (experimental)

Click **+ → Set up a new iPhone**. Repeat the [setup steps](#set-up-your-iphone)
for that phone. Pair one phone at a time and match each receiver separately.
We verified independent clicks on two physical iPhones.

Click **Grid view** to see all phones. Interacting with a phone selects its
tab and directs typing to it. Turn off the grid to open that tab.

- **Expand** opens a card’s tab directly.
- **Menu** appears over the sliders when you hover. Click it to show that
  phone’s controls in the top bar. Press **Esc** to return to the tabs.
- **Home** replaces the status on hover when local control is enabled or
  the cloud phone offers Home. Clicking the title also goes Home.

## Tab shortcuts

| Shortcut | Action |
| --- | --- |
| ⌘T | Open Add a Phone |
| ⌘W | Close the selected tab, including the focused phone in grid view |
| ⇧⌘W | Close the whole window |
| ⌘1–8 / ⌘9 | Select a tab by position / select the last tab |
| ⌃Tab / ⌃⇧Tab | Select the next / previous tab |
| ⇧⌘] / ⇧⌘[ | Select the next / previous tab |

With Settings, Devices or Add a Phone open, **⌘W** dismisses that view first.
Closing a live local tab asks for confirmation. Closing a cloud tab disconnects
the viewer and leaves the session running. Closing the last tab closes the window.

## Reload during local development

Run `./integrations/BetterMirroring/mac/build.sh --watch` to rebuild on changes,
or use `--reload` once. The app restores local receiver tabs. Choose each new
receiver on the iPhone and verify control again. Cloud viewers disconnect.
Use **+ → Open all** to reopen running cloud sessions.

## Verification

Run the same checks as macOS CI from the repo root. This tests the native UI,
local controls and cloud viewer, builds a temporary app, verifies its signature
and runs the bundled self-test. It leaves your installed app and sessions alone.

```sh
./integrations/BetterMirroring/mac/build.sh --check
```

The self-test constructs the native window, Bluetooth service and a sample
frame without advertising a device. To run the full receiver suite separately,
including shared and Windows tests where supported, use

```sh
uv run --isolated --no-project --python 3.12 \
  --with 'pylibairplay[net]==0.2.0' --with av==19.1.0 --with pillow==13.0.0 \
  --with aiohttp==3.14.5 --with pyobjc-framework-CoreBluetooth==13.1 \
  --with pyobjc-framework-Quartz==13.1 --with pyobjc-framework-WebKit==13.1 \
  python -m unittest discover -s wireless_iphone -t tests
```
