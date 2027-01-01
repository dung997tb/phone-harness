"""Standalone manual viewer entry point. Never start an agent session."""
import asyncio
import subprocess
import sys

import watch


async def self_test():
    """Exercise the installed backend and real viewer resources without a phone."""
    import aiohttp
    import av
    from zeroconf.asyncio import AsyncZeroconf  # noqa: F401

    av.CodecContext.create("h264", "r")
    if sys.platform == "win32":
        from windows_ble import Keyboard
        viewer = watch.DesktopWatch(make_device=Keyboard)
        # Use the packaged executable and the same private pipes as a real tab.
        command = viewer.command(1)
        result = subprocess.run([*command, "--self-test"], input=b"test", capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=20, check=True)
        if result.stdout != b"ready":
            raise RuntimeError("Receiver worker pipe check failed")
    else:
        from linux_receiver import LinuxWatch
        viewer = LinuxWatch()

    origin, ticket = (await viewer.start()).split("/#")
    try:
        async with aiohttp.ClientSession() as client:
            for path in ("/", "/watch.js", "/workspace.js"):
                async with client.get(origin + path) as response:
                    response.raise_for_status()
                    if not await response.read():
                        raise RuntimeError("Empty viewer asset " + path)
            async with client.ws_connect(origin + "/video", origin=origin) as ws:
                await ws.send_str(ticket)
                if (await ws.receive_json(timeout=5))["state"] != "idle":
                    raise RuntimeError("Viewer did not start idle")
    finally:
        await viewer.stop()


def main(args):
    if args == ["--self-test"]:
        asyncio.run(self_test())
    elif sys.platform == "win32" and args[:1] == ["--worker"]:
        if args == ["--worker", "1", "--self-test"]:
            if sys.stdin.buffer.read(4) != b"test":
                raise RuntimeError("Invalid pipe input")
            sys.stdout.buffer.write(b"ready")
        elif len(args) == 2 and args[1].isdecimal() and 1 <= int(args[1]) <= 9999:
            watch.run_worker(int(args[1]))
        else:
            raise SystemExit(2)
    elif sys.platform == "win32" and not args:
        try:
            asyncio.run(watch.preview())
        except (OSError, RuntimeError) as exc:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "BetterMirroring", 0x10)
            raise SystemExit(1)
    elif sys.platform == "linux" and args in ([], ["--no-browser"]):
        from linux_receiver import preview
        asyncio.run(preview(bool(args)))
    else:
        raise SystemExit("Unsupported BetterMirroring argument")


if __name__ == "__main__":
    main(sys.argv[1:])
