# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "pylibairplay[net]==0.2.0",
#   "av==19.1.0",
#   "pillow==13.0.0",
#   "aiohttp==3.14.5",
#   "dbus-fast==5.2.0",
#   "tesserocr==2.13.0",
#   "tessdata.fast-eng==1.0.0",
# ]
# ///

"""One Linux iPhone receiver. Preview and CLI sessions are separate."""
import argparse
import asyncio
from contextlib import AsyncExitStack, redirect_stdout
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from aiohttp import web

# The installed wheel puts these modules side by side. Use the portable parts
# of the desktop receiver in source checkouts, never its WinRT entry point.
here = Path(__file__).resolve().parent
if here.name == "linux":
    sys.path[:0] = [str(here.parent / "shared"), str(here.parent / "windows")]

import airplay
from linux_ble import adapter, local_name
from receiver import session
from watch import Watch, notice
from windows_devices import Directory


def state_dir():
    # Match Wireless in the CLI even when it is launched from another directory.
    root = Path(os.environ.get("XDG_STATE_HOME", ""))
    return (root if root.is_absolute() else Path.home() / ".local/state") / "phone-harness"


class LinuxWatch(Watch):
    """Reuse the muted AirPlay receiver, browser, per-stream grants and Home gesture."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The Linux backend supports one peripheral and no saved profiles.
        self.radio.directory = self.directory = Directory()
        self.authenticated = asyncio.Event()

    def record(self, event, screen=None):
        if event == "window_connected":
            self.authenticated.set()
        super().record(event, screen)

    async def page(self, req):
        page = await super().page(req)
        if req.path == "/":
            # The shared pane clones the first stylesheet into its shadow root.
            # Keep its required DOM elements but hide multi-phone actions.
            html = page.text.replace("Windows PC", "Linux host").replace("Windows", "Linux")
            html = html.replace("</style>", """
                #views, #devices, #add, #popOut, #setupTarget, #savePhone { display:none !important }
              </style>""", 1)
            before, marker, after = html.partition("<h3>6. Manage your iPhones</h3>")
            page.text = before + "</section>" + after.partition("</section>")[2] if marker else html
        return page

    async def manage_devices(self, ws, event, slot, controls=None, shown=False):
        await ws.send_json({"devices": []})

    async def channel(self, req):
        if req.path != "/video":
            raise web.HTTPNotFound()
        # Match the exact short name advertised by BlueZ, including on a remote viewer.
        self.options["pc"] = local_name()
        return await super().channel(req)

    async def stream(self, ws, slot):
        # Scope D-Bus and all registration state to one Start/Stop, never the window.
        # An unavailable adapter still allows a muted, view-only mirror.
        async with AsyncExitStack() as stack:
            device = None
            try:
                async with asyncio.timeout(8):
                    device = await stack.enter_async_context(adapter())
            except (RuntimeError, OSError):
                notice("Bluetooth unavailable. Viewing only.")

            def make_device(*, touch, home):
                if device is None:
                    raise RuntimeError("No Linux Bluetooth peripheral.")
                return device

            self.make_device = make_device
            try:
                return await super().stream(ws, slot)
            finally:
                self.make_device = None


def browser():
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        if path := shutil.which(name):
            return path
    raise RuntimeError("Use Chromium or Chrome, or pass --no-browser for an SSH tunnel.")


async def open_browser(watch, executable, url):
    # Other Linux users may see the browser's process arguments. Pass only
    # a file path in a private directory and delete it at first authentication.
    with tempfile.TemporaryDirectory(prefix="phone-harness-preview-") as folder:
        page = Path(folder) / "open.html"
        page.write_text(f'<!doctype html><meta http-equiv="refresh" content="0; url={url}">',
                        encoding="utf-8")
        # Do not pass PyInstaller's bundled library directory to the system browser.
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
            else:
                env.pop("LD_LIBRARY_PATH", None)
        subprocess.Popen([executable, "--window-size=430,880", "--app=" + page.as_uri()],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        await asyncio.wait_for(watch.authenticated.wait(), 45)


async def preview(no_browser):
    if not no_browser and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise RuntimeError("No Linux display. Run preview --no-browser for an SSH tunnel.")
    executable = None if no_browser else browser()
    watch = LinuxWatch(preferences_path=state_dir() / "BetterMirroring.json")
    url = await watch.start()
    watch.close_timer.cancel()
    try:
        if no_browser:
            # Give a human time to set up a same-port SSH forward. Retain Watch's
            # strict Host + Origin checks, secret URL fragment and single viewer.
            port = watch.host.split(":")[1]
            print(f"Forward -L 127.0.0.1:{port}:127.0.0.1:{port} over SSH. "
                  "Open this private URL within five minutes. Do not share it.", flush=True)
            print(url, flush=True)
        # The pairing PIN belongs in the preview, never in launcher output.
        with open(os.devnull, "w") as sink, redirect_stdout(sink):
            try:
                if no_browser:
                    await asyncio.wait_for(watch.authenticated.wait(), 300)
                else:
                    await open_browser(watch, executable, url)
            except TimeoutError:
                raise RuntimeError("No browser connected. Check the browser or SSH forward and retry.") from None
            await watch.closed.wait()
    finally:
        await watch.stop()


async def run(action, *, no_browser=False):
    if sys.platform != "linux":
        raise RuntimeError("This receiver requires Linux.")
    if action == "preview":
        await preview(no_browser)
        return

    from linux_ocr import check, session_ocr
    check()
    async with adapter() as device:
        if action == "doctor":
            print("Linux OCR and BlueZ GATT/advertising available. "
                  "Pairing, input and AirPlay require a real iPhone.")
            return
        print("Use one upright iPhone for BOTH links. Turn on Accessibility > Zoom at 1×. "
              "Local programs running as you can read and control it. Ctrl+C stops the session.",
              flush=True)
        await device.start()
        with session_ocr():
            await airplay.serve(airplay.Screen(), lambda screen, name, pin:
                                session(device, screen, state_dir=state_dir()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("doctor", "start", "preview"))
    parser.add_argument("--no-browser", action="store_true", help="Print a private loopback preview URL")
    args = parser.parse_args()
    if args.no_browser and args.action != "preview":
        parser.error("--no-browser requires preview")
    try:
        asyncio.run(run(args.action, no_browser=args.no_browser))
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError) as exc:
        sys.exit(str(exc))
