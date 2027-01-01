"""A real loopback Linux preview with synthetic H.264 and a private test bus."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from urllib.request import url2pathname
from unittest.mock import patch

import aiohttp
from PIL import Image

from .test_linux_ble import BlueZFixture, ble
from .test_airplay import encode
from linux_receiver import LinuxWatch, open_browser, preview, state_dir
from reports import HOME, KEYBOARD
from digitizer import TOUCH, EMPTY, finger


class LinuxPreview(BlueZFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.mirrors = 0

        async def mirror(screen, ready):
            self.mirrors += 1
            screen.video(next(encode([Image.new("RGB", (320, 640), "white")])))
            await ready(screen, "Test receiver", "1234")

        self.watch = LinuxWatch(mirror)
        self.origin, self.secret = (await self.watch.start()).split("/#")
        self.addAsyncCleanup(self.watch.stop)
        self.client = await self.enterAsyncContext(aiohttp.ClientSession())

    @asynccontextmanager
    async def radio(self):
        async with ble.adapter(address=self.address) as device:
            self.device = device
            yield device

    async def until(self, field, value):
        async with asyncio.timeout(5):
            while True:
                msg = await self.ws.receive()
                if msg.type == aiohttp.WSMsgType.BINARY:
                    self.video = msg.data
                else:
                    self.assertEqual(msg.type, aiohttp.WSMsgType.TEXT)
                    data = msg.json()
                    if data.get(field) == value:
                        return data

    async def connect(self):
        self.ws = await self.enterAsyncContext(self.client.ws_connect(
            self.origin + "/video", origin=self.origin))
        await self.ws.send_str(self.secret)
        idle = await self.until("state", "idle")
        self.assertEqual(idle["pc"], ble.local_name())
        self.assertFalse(self.calls)
        self.assertEqual(self.mirrors, 0)

    async def test_preview_only_allows_one_phone(self):
        async with self.client.get(self.origin) as response:
            html = await response.text()
            self.assertIn("Linux host", html)
            self.assertNotIn("Manage your iPhones", html)
            self.assertIn("#setupTarget, #savePhone { display:none", html)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        async with self.client.get(self.origin + "/workspace.js") as response:
            self.assertEqual(response.status, 200)
        await self.connect()
        with self.assertRaises(aiohttp.WSServerHandshakeError) as error:
            await self.client.ws_connect(self.origin + "/video/2", origin=self.origin)
        self.assertEqual(error.exception.status, 404)
        await self.ws.send_json({"type": "save", "name": "Test"})
        self.assertEqual((await self.ws.receive_json(timeout=3))["devices"], [])
        self.assertFalse(self.watch.directory.saved)

    async def test_linux_view_only_without_bluez(self):
        with patch("linux_receiver.adapter", side_effect=RuntimeError("No BlueZ")):
            await self.connect()
            await self.ws.send_str("start")
            await self.until("control", "unavailable")
            await self.ws.send_str("displayed")
            await self.ws.send_json({"type": "enable", "width": 320, "height": 640})
            self.assertIsNone((await self.until("control", "unavailable"))["grant"])
            self.assertEqual(self.video[0], 1)
            await self.ws.send_str("stop")
            await self.until("state", "ended")

    async def test_control_requires_confirmation_and_releases_on_stop(self):
        with patch("linux_receiver.adapter", self.radio):
            await self.connect()
            await self.ws.send_str("start")
            await self.until("control", "waiting")
            await self.subscribe(KEYBOARD)
            touch = await self.subscribe(TOUCH)
            home = await self.subscribe(HOME)
            ready = await self.until("control", "ready")
            self.assertIsNone(ready["grant"])
            self.assertTrue(ready["offer"])
            target, = ready["targets"]
            self.assertTrue(target["selected"])
            self.assertFalse(target["blocked"])
            enable = {"type": "enable", "width": 320, "height": 640, "offer": ready["offer"]}
            await self.ws.send_json(enable)
            self.assertIsNone((await self.until("control", "ready"))["grant"])
            await self.ws.send_str("displayed")
            await self.ws.send_json({**enable, "offer": "expired"})
            self.assertIsNone((await self.until("control", "ready"))["grant"])
            await self.ws.send_json(enable)
            grant = (await self.until("control", "ready"))["grant"]
            self.assertTrue(grant)
            await self.ws.send_json({"type": "home", "grant": grant})
            await self.until("ack", grant)
            self.assertEqual((home.recv(1), home.recv(1)), (b"\x01", b"\x00"))
            await self.ws.send_json({**enable, "type": "touch", "phase": "down", "x": 160,
                                     "y": 320, "grant": grant})
            await self.until("ack", grant)
            self.assertEqual(touch.recv(64), finger((5000, 5000)))
            await self.ws.send_str("stop")
            await self.until("state", "ended")
            self.assertEqual(touch.recv(64), finger((5000, 5000), down=False))
            self.assertEqual(touch.recv(64), EMPTY)
            self.assertFalse(self.device.bus.connected)
            self.assertEqual(self.calls[-1], "UnregisterApplication")
            await self.ws.send_str("start")
            self.assertIsNone((await self.until("control", "waiting"))["grant"])
            self.assertIsNone(self.device.peer)
            await self.ws.send_str("stop")
            await self.until("state", "ended")

    async def test_failed_advertisement_releases_gatt_while_video_continues(self):
        self.fail_registration = True
        with patch("linux_receiver.adapter", self.radio):
            await self.connect()
            await self.ws.send_str("start")
            await self.until("control", "unavailable")
            self.assertIn("UnregisterApplication", self.calls)
            self.assertFalse(self.device.registered)
            self.assertFalse(self.device.bus.connected)
            await self.ws.send_str("stop")
            await self.until("state", "ended")
            self.assertEqual(self.video[0], 1)
            self.assertEqual(self.calls.count("UnregisterApplication"), 1)

    async def test_relative_xdg_state_is_ignored(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.dict(os.environ, HOME=home, XDG_STATE_HOME="untrusted"):
            self.assertEqual(state_dir(), Path(home) / ".local/state/phone-harness")

    async def test_appimage_restores_system_libraries_for_chromium(self):
        self.watch.authenticated.set()
        for original in (None, "/system"):
            with self.subTest(original=original), patch("sys.frozen", True, create=True), \
                    patch.dict(os.environ, LD_LIBRARY_PATH="/bundled"), \
                    patch("linux_receiver.subprocess.Popen") as launch:
                os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
                if original is not None:
                    os.environ["LD_LIBRARY_PATH_ORIG"] = original
                await open_browser(self.watch, "chromium", self.origin)
                self.assertEqual(launch.call_args.kwargs["env"].get("LD_LIBRARY_PATH"), original)
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundled")

    async def test_local_browser_ticket_is_private_and_deleted_on_connection(self):
        launched = asyncio.get_running_loop().create_future()

        def open_browser(command, **kwargs):
            launched.set_result(command)

        with patch.dict(os.environ, DISPLAY=":0"), \
                patch("linux_receiver.browser", return_value="chromium"), \
                patch("linux_receiver.subprocess.Popen", side_effect=open_browser):
            task = asyncio.create_task(preview(False))
            try:
                command = await asyncio.wait_for(launched, 5)
                target = next(arg[6:] for arg in command if arg.startswith("--app="))
                self.assertEqual(urlsplit(target).scheme, "file")
                page = Path(url2pathname(urlsplit(target).path))
                self.assertEqual(page.parent.stat().st_mode & 0o077, 0)
                content = page.read_text()
                url = content.split("url=", 1)[1].split('"', 1)[0]
                origin, ticket = url.split("/#")
                self.assertTrue(origin.startswith("http://127.0.0.1:"))
                self.assertFalse(any(ticket in part for part in command))
                async with self.client.ws_connect(origin + "/video", origin=origin) as ws:
                    await ws.send_str(ticket)
                    self.assertEqual((await ws.receive_json(timeout=3))["state"], "idle")
                    async with asyncio.timeout(3):
                        while page.exists():
                            await asyncio.sleep(.01)
                await asyncio.wait_for(task, 8)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_no_desktop_does_not_try_to_start_a_browser(self):
        with patch.dict(os.environ, DISPLAY="", WAYLAND_DISPLAY=""), \
                patch("linux_receiver.subprocess.Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "no-browser"):
                await preview(False)
            launch.assert_not_called()

    async def test_remote_preview_prints_only_a_loopback_url_and_needs_a_ticket(self):
        launched = asyncio.get_running_loop().create_future()

        def output(message, **kwargs):
            if message.startswith("http://"):
                launched.set_result(message)

        with patch("linux_receiver.print", output), patch("linux_receiver.browser") as browser:
            task = asyncio.create_task(preview(True))
            try:
                url = await asyncio.wait_for(launched, 5)
                self.assertTrue(url.startswith("http://127.0.0.1:"))
                origin, ticket = url.split("/#")
                async with self.client.ws_connect(origin + "/video", origin=origin) as ws:
                    await ws.send_str("invalid")
                    self.assertEqual((await ws.receive(timeout=3)).type, aiohttp.WSMsgType.CLOSE)
                async with self.client.ws_connect(origin + "/video", origin=origin) as ws:
                    await ws.send_str(ticket)
                    self.assertEqual((await ws.receive_json(timeout=3))["state"], "idle")
                browser.assert_not_called()
                self.assertFalse(self.calls)
                await asyncio.wait_for(task, 8)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
