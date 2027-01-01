# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "pylibairplay[net]==0.2.0",
#   "av==19.1.0",
#   "pillow==13.0.0",
#   "aiohttp==3.14.5",
#   "winrt-runtime==4.2.1; sys_platform == 'win32'",
#   "winrt-Windows.Foundation==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Foundation.Collections==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Storage.Streams==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Media.Ocr==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Graphics.Imaging==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Globalization==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Devices.Bluetooth==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Devices.Bluetooth.GenericAttributeProfile==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Devices.Enumeration==4!10.0.28000.3231; sys_platform == 'win32'",
#   "winrt-Windows.Devices.Radios==4!10.0.28000.3231; sys_platform == 'win32'",
# ]
# ///

"""Opt-in Windows receiver for the local Phone Harness transport."""
import argparse
import asyncio
from pathlib import Path
import socket
import sys

# The CLI wheel places the shared modules beside this script. A source checkout
# keeps them in a sibling directory so neither build imports the other.
here = Path(__file__).resolve().parent
if here.name == "windows":
    sys.path.insert(0, str(here.parent / "shared"))

from airplay import Screen, serve
from phone_ops import Phone
from reports import connected
from tool_access import Access


async def session(device, screen, *, state_dir=None):
    """Let a viewer wait for video. Enable control only with both links."""
    access = Access(Phone(device, screen), state_dir)
    paired = False
    try:
        while not screen.ended.is_set():
            if connected(device) and not paired:
                paired = True
                print("Bluetooth connected.", flush=True)
            touch_ready = access.phone.touch is None or access.phone.touch.subscribed()
            if paired and touch_ready:
                announce = not access.ready.is_set()
                if access.endpoint is None:
                    await access.enable(wait_for_video=not screen.usable())
                if screen.usable() and announce:
                    access.publish()
                    print("Ready. Keep this process running. Check with 'phone-harness doctor ios'.", flush=True)
                elif access.ready.is_set() and not screen.usable():
                    raise RuntimeError("Screen Mirroring stopped updating.")
            elif access.endpoint is not None:
                raise RuntimeError("Bluetooth touch disconnected.")
            if screen.first_frame.is_set():
                await asyncio.sleep(.2)
            else:
                # Publish the endpoint as soon as the first picture arrives.
                try:
                    await asyncio.wait_for(screen.first_frame.wait(), .2)
                except TimeoutError:
                    pass
    finally:
        await access.close()


async def run(action, *, touch=False):
    if sys.platform != "win32":
        raise RuntimeError("This receiver requires Windows.")
    if action == "preview":
        from watch import preview
        print("Use trusted Wi-Fi and pair each iPhone separately. Programs running"
              " as you can read and control connected phones. Close the preview or press Ctrl+C to stop.",
              flush=True)
        await preview()
        return
    from windows_ble import Keyboard, adapter_check
    from winrt.windows.media.ocr import OcrEngine

    if not OcrEngine.try_create_from_user_profile_languages():
        raise RuntimeError("Install a Windows OCR language before starting the receiver.")
    if action == "doctor":
        await adapter_check()
        print("Windows OCR and Bluetooth LE peripheral mode are available.")
        return

    device = Keyboard(touch=touch)
    try:
        await device.create()
        await device.advertise()
        if touch:
            print("Direct touch requires portrait orientation and Accessibility > Zoom on at 1×.", flush=True)
        print("In iPhone Settings > Bluetooth, connect to", socket.gethostname().split(".")[0],
              "and confirm matching codes if asked.", flush=True)
        print("Local programs running as you can read and control the connected iPhone."
              " Press Ctrl+C to stop.", flush=True)
        await serve(Screen(), lambda screen, name, pin: session(device, screen))
    finally:
        device.stop()
        print("Bluetooth stopped.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("doctor", "start", "preview"),
                        help="Check Windows support, start a session or open a local preview.")
    parser.add_argument("--touch", action="store_true", help="Opt into direct Bluetooth touch in portrait")
    try:
        args = parser.parse_args()
        asyncio.run(run(args.action, touch=args.touch))
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError) as exc:
        sys.exit(str(exc))
