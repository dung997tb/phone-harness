"""Exercise the real receiver lifecycle and CLI with offline input and video."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import av
from PIL import Image

from airplay import Screen
from digitizer import TOUCH, EMPTY
from navigation import launch, open_search, send
from receiver import session
from reports import IDLE, KEYBOARD, POINTER, key_report, keys, strokes
from .test_reports import FakeDevice


class ReceiverTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_receiver_finds_shared_modules_outside_the_checkout(self):
        from . import ROOT

        # Run the actual script without this test package's sys.path additions.
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-E", str(ROOT / "windows" / "receiver.py"), "--help",
            cwd=self.home, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        self.assertEqual(proc.returncode, 0, err.decode(errors="replace"))
        self.assertIn(b"preview", out)

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home / "phone-harness"
        self.file = self.state / "wireless-session.json"
        self.device = FakeDevice()
        self.screen = Screen()

    def feed(self, shade=110):
        self.screen.frame = av.VideoFrame.from_image(Image.new("RGB", (298, 620), (shade,) * 3))
        self.screen.count += 1
        self.screen.updated = time.monotonic()

    async def start(self):
        self.running = asyncio.create_task(session(self.device, self.screen, state_dir=self.state))
        self.addAsyncCleanup(self.finish)
        await asyncio.sleep(0)

    async def finish(self):
        self.screen.close()
        await asyncio.gather(self.running, return_exceptions=True)

    async def ready(self):
        async with asyncio.timeout(3):
            while not self.file.exists():
                if self.running.done():
                    await self.running
                    self.fail("Early shutdown")
                await asyncio.sleep(.02)
        self.assertEqual(self.device.events, [])

    async def cli(self, script, *args, platform="wireless"):
        env = dict(os.environ, LOCALAPPDATA=str(self.home), XDG_STATE_HOME=str(self.home),
                   PH_AGENT_WORKSPACE=str(self.home),
                   PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"),
                   PHONE_HARNESS_HOME=str(self.home), PHONE_HARNESS_NO_UPDATE_CHECK="1",
                   DO_NOT_TRACK="1")
        if platform is None:
            env.pop("PHONE_HARNESS_PLATFORM", None)
        else:
            env["PHONE_HARNESS_PLATFORM"] = platform
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "phone_harness.run", *args, env=env, cwd=self.home,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate(script.encode())
        return proc.returncode, out.decode(), err.decode()

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Personal iPhone onboarding")
    async def test_ios_default_drives_this_session_without_a_wireless_override(self):
        self.device.touch = True
        self.device.peers[TOUCH] = {"phone": None}
        self.feed()
        await self.start()
        await self.ready()
        for args in (("config", "set", "platform", "ios"), ("--doctor",), ("doctor", "ios")):
            code, out, err = await self.cli("", *args, platform=None)
            self.assertEqual(code, 0, out + err)
        host = "Linux" if sys.platform == "linux" else "Windows"
        self.assertIn(host + " iPhone connected", out)
        self.assertFalse(self.device.events)
        code, out, err = await self.cli(
            'print(connection_state(), ensure_device()["w"])\ntap(149, 310)', platform=None)
        self.assertEqual(code, 0, err)
        self.assertIn("ready 298", out)
        self.assertEqual(self.device.events.count((TOUCH, EMPTY)), 1)

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Local receiver CLI")
    async def test_cli_waits_for_video_and_stops_with_mirror(self):
        await self.start()
        self.assertFalse(self.file.exists())
        self.feed()
        await self.ready()
        sid = json.loads(self.file.read_text())["id"]
        code, out, err = await self.cli(
            'from phone_harness.helpers import phone\n'
            f'assert phone.name == "wireless" and phone.session_id == "{sid}"\n'
            'print(connection_state(), ensure_device()["w"])\npress("cmd+space")')
        self.assertEqual(code, 0, err)
        self.assertIn("ready 298", out)
        self.assertEqual(self.device.events, [(KEYBOARD, r) for r in keys("cmd+space")])
        self.screen.close()
        await asyncio.wait_for(self.running, 2)
        self.assertFalse(self.file.exists())
        code, out, err = await self.cli("print(connection_state())")
        self.assertNotEqual(code, 0)
        self.assertIn("phone-harness iphone start", out + err)

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Local receiver CLI")
    async def test_cli_touch_requires_subscription_and_drives_real_helper_calls(self):
        self.device.touch = True
        self.feed()
        await self.start()
        await asyncio.sleep(.03)
        self.assertFalse(self.file.exists())
        self.device.peers[TOUCH] = {"phone": None}
        await self.ready()
        code, out, err = await self.cli(
            'tap(149, 310)\nswipe("up")\nscroll("down")')
        self.assertEqual(code, 0, err)
        self.assertTrue(all(kind == TOUCH for kind, packet in self.device.events))
        self.assertEqual(self.device.events.count((TOUCH, EMPTY)), 3)
        self.assertEqual(self.device.events[0][1][2:6], bytes.fromhex("88 13 88 13"))
        self.device.peers[TOUCH] = {}
        with self.assertRaisesRegex(RuntimeError, "touch disconnected"):
            await asyncio.wait_for(self.running, 2)
        self.assertFalse(self.file.exists())

    async def test_no_bluetooth_no_control_and_no_device_switch(self):
        self.feed()
        self.device.peers = {KEYBOARD: {}, POINTER: {}}
        await self.start()
        self.assertFalse(self.file.exists())
        self.device.peers[KEYBOARD]["phone"] = None
        await self.ready()
        self.device.peers[KEYBOARD] = {"different":None}
        with self.assertRaisesRegex(RuntimeError, "changed"):
            await asyncio.wait_for(self.running, 2)
        self.assertFalse(self.file.exists())
        self.assertFalse(self.device.events)

    async def test_cancel_releases_access(self):
        self.feed()
        await self.start()
        await self.ready()
        self.running.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.running
        self.assertFalse(self.file.exists())

    async def test_stale_mirror(self):
        self.feed()
        await self.start()
        await self.ready()
        self.screen.updated -= 90
        with self.assertRaisesRegex(RuntimeError, "stopped updating"):
            await asyncio.wait_for(self.running, 2)
        self.assertFalse(self.file.exists())

    async def test_input_releases_key_if_video_ends(self):
        self.feed()
        async def interrupt(kind, report):
            self.device.events.append(report)
            self.screen.close()
        self.device.send = interrupt
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            await send(self.device, self.screen, strokes("AB"))
        self.assertEqual(self.device.events, [key_report("A"), IDLE])

    async def test_does_not_type_without_confirmed_search(self):
        self.feed()
        with patch("navigation.recognize", return_value=[{"text":"Search"}]):
            with self.assertRaisesRegex(RuntimeError, "verify Search"):
                await open_search(self.device, self.screen, timeout=.05)
        self.assertEqual(self.device.events, [(KEYBOARD, r) for r in keys("cmd+space")])

    async def test_keyboard_launch_checks_result_before_enter(self):
        self.feed()
        async def keyboard(kind, report):
            self.device.events.append(report)
            if report == IDLE:
                self.feed(230 if len(self.device.events) <= 4 else 60)
        self.device.send = keyboard
        rows = [{"text":"Top Hit"}, {"text":"Wrong app","x":45,"y":90}]
        with patch("navigation.recognize", return_value=rows), patch("navigation.open_search") as search, \
             patch.object(self.screen, "text", return_value=[{"text":"Search"}]), \
             patch("navigation.observe") as observe:
            with self.assertRaisesRegex(RuntimeError, "no longer selected"):
                await launch(self.device, self.screen, "Notes")
            search.assert_awaited_once()
            observe.assert_awaited_once()
        self.assertEqual(self.device.events, list(strokes("notes")))
