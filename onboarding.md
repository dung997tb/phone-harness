# Onboarding

You are setting up phone-harness with the user, once. Ask as little as
possible: detect what is already in place, and stop only for the steps that
need the user's hands. Tell them exactly what to do on the phone or in System
Settings, then wait.

## 0. Look before you ask

Check the OS, shell, network availability and `phone-harness --version`.
Wait for the user's phone choice before running `phone-harness doctor`.
On Windows and Linux even iPhone diagnostics can download dependencies.
Ask for permission first.

## 1. Choose a phone

If the user hasn’t already chosen, ask which phone they want.

> Which phone should be your default — your iPhone, an Android on your desk,
> or a phone in the cloud (Android or iPhone)?

Offer **their own iPhone on macOS, Windows or Linux** even if no phone is
plugged in. If they want both local phones, ask which to set up first and
which should be the default.

For a personal iPhone, follow step 2. For Android, go to step 3. For a
cloud phone, go to step 6. If installs are unavailable, explain that
constraint and offer the [API](setup/api.md) for cloud phones.

## 2. Personal iPhone

Follow the section for the computer running the agent. Keep attached cloud
sessions separate. Use `PHONE_HARNESS_PLATFORM=ios` only for personal iPhone
commands in this session, including verification and the demo.

### Windows and Linux

Offer BetterMirroring before running iPhone diagnostics or starting the
receiver. If the user already approved this session, reuse that approval.

> May I download and start BetterMirroring so I can control your iPhone
> over AirPlay and Bluetooth? During the ten-minute session, other programs
> running as your computer user can also see and control the phone.

**Wait for a yes.** If they decline, skip the download and stop this setup.
Do not switch devices or rent a phone. On Windows, use a Windows terminal
outside WSL. On Linux, use the Linux receiver directly.

1. Check `phone-harness iphone --help` for `start`. If supported, use the
   installed CLI. If the command is missing, follow [Older CLI](install.md#older-cli).
   After `--prepare`, use the command with that exact verified archive
   in place of `phone-harness` for every operation in this iPhone session,
   in every terminal. Stop if preparation or verification fails. Keep
   following this guide even if the archive's bundled skill is older.
2. Run `phone-harness doctor ios`. If the chosen phone is already connected,
   skip to **Verify**. If unsure of the target, stop and ask. A failed
   connection check is expected before pairing. Proceed only if the
   Bluetooth and OCR checks pass.
3. `phone-harness iphone preview` is for manual use. Even **Enable Control**
   there gives no agent access. Ask the user to close their preview if open.
   Run `phone-harness iphone start` in a separate terminal and keep it running.
4. Give the user the printed Bluetooth and Screen Mirroring names. On the
   same trusted Wi-Fi, have them unlock **one iPhone**, pair it in
   **Settings → Bluetooth** and choose the receiver in **Control Center →
   Screen Mirroring** on that same phone. Have the user confirm matching
   codes and enter the AirPlay code on the phone only if prompted.
   For touch, keep the phone upright with **Settings → Accessibility →
   Zoom** on at **1×**.
5. Wait for **Ready** (live video, keyboard and touch), then go to **Verify**.

After the demo, on refusal or if setup is interrupted, stop only the
receiver you started. Use Ctrl+C or have the user stop Screen Mirroring.
Leave pre-existing sessions alone.

If a check fails, help with the specific requirement in the
[Windows guide](integrations/BetterMirroring/windows/README.md#connect-for-cli-use)
or [Linux guide](integrations/BetterMirroring/linux/README.md#cli-access).

### Mac

Agent control uses Apple’s iPhone Mirroring. If BetterMirroring is already
in Applications, leave it alone. Otherwise offer it once as an optional extra.

> Would you also like me to download and install BetterMirroring? It lets
> you mirror and control an unlocked iPhone yourself. I’ll still use
> Apple’s iPhone Mirroring for agent tasks.

Only after they agree, download the [Mac source installer](integrations/BetterMirroring/downloads/BetterMirroring-macOS.zip?raw=1),
unzip it and run `sh BetterMirroring-macOS.command` in the extracted folder.
It builds locally with uv. Don’t open a second mirroring session. If they
decline or the install fails, continue with Apple’s setup.

- Pair iPhone Mirroring with the phone once (open the app; the pairing prompts
  need the physical phone).
- Grant **Accessibility** and **Screen Recording** in System Settings →
  Privacy & Security to the app that runs your commands (a terminal, or your
  own agent app). `phone-harness doctor ios` names that app. Screen Recording
  takes effect after that app restarts.

Check first — `phone-harness doctor ios` — and only ask for what is missing.
Keep the physical iPhone **locked**. Bring the Mirroring window forward
for verification. If it shows a prompt, wait for the user to clear it.

## 3. Android

- Use `phone-harness doctor android` to check for adb. Follow the
  [Android guide](setup/android.md) or the install hint for this OS.
- Ask whether they have a USB cable handy.
  - **USB:** Developer options (Settings → About phone → tap Build number 7×)
    → USB debugging → plug in → tap Allow ("Always allow from this computer").
  - **Wi‑Fi:** Developer options → Wireless debugging (on; same Wi‑Fi as the
    computer) → tap the row → "Pair device with pairing code" → they read you the
    6 digits → `phone-harness android pair CODE`.
- `phone-harness config set platform android` if it is the default.

Check with `phone-harness android` and `phone-harness --doctor android`.

## 4. Verify

Confirm the chosen local phone first. If a cloud Android makes the adb
target uncertain, stop and ask. Use `PHONE_HARNESS_PLATFORM=ios` or
`PHONE_HARNESS_PLATFORM=android` for that process only. Run the matching
`phone-harness doctor ios` or `phone-harness doctor android`. For an iPhone
using the verified archive, keep using it through the demo.

Check that `connection_state()` returns `ready`. If it doesn’t, stop and
report the status. On Mac the physical iPhone stays locked. Have the user
clear any prompts in the Mirroring window. For a Windows or Linux iPhone
or a desk Android, keep the phone unlocked and check `ensure_device()`.

For a read-only proof, inspect `screenshot()` and read `screen()`. Describe
what you see to the user. If the picture is blank or text is missing, ask
them to show a readable screen and wait. Send no taps, swipes or keystrokes.

If the user chose this iPhone as their default, run
`phone-harness config set platform ios` with the same CLI after the proof.

## 5. Demo (opt-in)

Ask whether to open phone-harness.com on the phone (Safari on iPhone, Chrome
on Android), tap "Star on GitHub" and star the repo for them. Wait for an
explicit yes before opening the browser. If they decline, finish here.

Verify the page and repository before acting. Leave an existing star in
place. Let the user handle any sign-in. Check the result on screen.
If the session pauses, disconnects, changes phones or shows a lock screen,
stop and report the status. Repeat verification before resuming.

## 6. Then, a cloud Android (offer it once, after the demo)

Phone Harness Cloud rents the user their own Android in the cloud: the same
helpers, nothing to pair, and the phone keeps its apps and logins between
sessions. **New accounts start with $5 of credit — the first 100 minutes are
free.** If the user chose a cloud phone at the start, follow the
[cloud setup guide](setup/cloud.md) for that phone. Otherwise offer a cloud
Android only once, after the demo on their own phone.

"Want a cloud Android as well? Same tools, nothing to plug in, and your first
100 minutes are free. It is a one-time sign-in in your browser."

For an iPhone user the pitch is testing on Android without owning one; for an
Android user it is a second, always-available phone. If they say no, note it
in the summary and move on. If yes:

- If sign-in is needed, `phone-harness cloud login` prints a URL and code.
  Their browser opens. They sign in or create an account themselves.
  (If sign-ups happen to be on a waitlist at the time, they join it there;
  the sign-in then times out and they come back once invited.) Never click
  Sign up, Join or Approve for them.
- Confirm the intended phone and cost before starting. Check
  `phone-harness config get cloud.phone`. If the setting is empty,
  `phone-harness cloud start` starts a temporary Android without a catalog
  selection. Otherwise it uses the configured phone. For a different
  target, use `phone-harness cloud start PHONE` with the chosen id or
  label from `phone-harness cloud ls`. If unsure, stop and ask.
- On the chosen cloud phone, repeat the read-only proof without a local
  platform override and ask separately for the step 5 demo. Keep it to a
  few minutes. A cloud Android bills by the minute against their credit.
  A cloud iPhone is a flat subscription and does not bill by the minute.
  Use `phone-harness cloud stop SID` only for the session you started for
  this demo. Leave pre-existing sessions alone.
- A user who wants a cloud iPhone and has none on the account (`phone-harness
  cloud ls` lists no iOS phone) reserves one: ask whether it should have an
  eSIM, which plan, how many, and what it is for, then `phone-harness cloud
  reserve ...`. Reserving takes a $20 per phone refundable deposit. The
  command prints a quote, which is authoritative, and a Stripe Checkout link.
  Hand them the link and stop: paying is theirs, like signing up.
  Reservations are for iPhones only (with or without eSIM). Cloud Android
  emulators are on the $20 plan and are not reserved.

## Rules

Never type a PIN. Never change a phone setting without asking. Never sign the
user up for anything or spend their cloud credit beyond the proof. Connecting
the phone is the user's job — relay the doctor's message and wait; don't
retry-loop. After this, day-to-day usage is the phone-harness skill.
For setup and troubleshooting, see [install.md](install.md).
