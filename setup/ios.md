# Use your own iPhone

Choose the computer running Phone Harness. All three platforms use `ios`.

## Windows and Linux

You can control an iPhone on either platform with BetterMirroring. For
agent control, use the [Windows](../integrations/BetterMirroring/windows/README.md#connect-for-cli-use)
or [Linux](../integrations/BetterMirroring/linux/README.md#cli-access)
receiver. Both are experimental. Use the same trusted network and a
Bluetooth adapter that supports LE peripheral mode.

1. Give the agent permission to download and start the receiver. While
   connected, other programs running as your user can also control the phone.
2. Check `phone-harness iphone --help`. If missing, see [Older CLI](../install.md#older-cli).
   Run `phone-harness doctor ios`. Reuse a ready session. Otherwise check
   Bluetooth and OCR, then run `phone-harness iphone start`. Leave that terminal open.
3. Pair the unlocked phone with the computer and select the named receiver
   under **Control Center → Screen Mirroring**. Check that both connections
   use the same phone. Leave **Accessibility → Zoom** on at **1×** for touch.
4. Run `phone-harness doctor ios` again. Use `PHONE_HARNESS_PLATFORM=ios`
   for personal iPhone commands, especially if a cloud session is attached.
   Stop with Ctrl+C or Stop Mirroring. Each session lasts up to ten minutes.

For manual control, [download the preview](../integrations/BetterMirroring/README.md#downloads)
or run `phone-harness iphone preview` separately.

## Mac

Phone Harness uses Apple’s iPhone Mirroring for agent tasks. For manual
control of an unlocked phone, [BetterMirroring](../integrations/BetterMirroring/README.md#downloads)
is an optional download.

### Mac requirements

- A Mac on macOS 15 (Sequoia) or later, with the iPhone Mirroring app.
  Apple's own requirements apply: an iOS 18+ iPhone signed in to the same
  Apple ID, nearby, locked, with Bluetooth and Wi-Fi on.
- Python 3.10+ and the Mac-only dependencies, which the normal install pulls.
- Two macOS permissions for **the app that runs Python** (the terminal, or
  the agent's own app if it runs commands itself), in System Settings >
  Privacy & Security:
  - **Accessibility**: taps and typing. Takes effect at once.
  - **Screen Recording**: seeing the phone. Takes effect after that app
    restarts.
  macOS asks about the outermost app, not Python itself; `phone-harness
  doctor ios` prints its name when a permission is missing.

```bash
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
open "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
```

### Steps only the user can do

1. Open iPhone Mirroring once and finish pairing (needs the phone in hand).
2. Grant the two permissions above, then restart the app that runs Python.

### Check

`phone-harness doctor ios`. It checks each step in order and names the first
one that is missing. If it passes but taps or capture do nothing, look for a
macOS permission prompt on the Mac.
