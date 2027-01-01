"""Exercise the loopback stream with encoded frames and a fake BLE peripheral."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import aiohttp
import av
from PIL import Image

from airplay import Screen
from digitizer import EMPTY, TOUCH
from live import Video
from phone_ops import Phone
from receiver import session
from reports import IDLE, KEYBOARD, connected, key_report
from tool_access import Access
from .test_airplay import encode
from .test_reports import FakeDevice


class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.device = FakeDevice()
        self.device.touch = True
        self.device.peers[TOUCH] = {"phone": None}
        connected(self.device)
        self.screen = Screen()
        self.units = list(encode([Image.new("RGB", (240, 360), (n, n, n)) for n in range(3)]))
        self.screen.video(self.units[0])
        self.service = Access(Phone(self.device, self.screen), Path(tmp.name))
        await self.service.enable()
        self.addAsyncCleanup(self.service.close)
        grant = self.service.endpoint
        self.url = f"http://127.0.0.1:{grant['port']}/sessions/{grant['id']}"
        self.auth = {"Authorization": "Bearer " + grant["token"]}
        self.client = aiohttp.ClientSession()
        self.addAsyncCleanup(self.client.close)

    async def connect(self):
        self.ws = await self.client.ws_connect(self.url + "/live", headers=self.auth)
        self.addAsyncCleanup(self.ws.close)
        self.assertEqual(await self.ws.receive_json(timeout=2), {"type": "ready", "touch": True})
        return await self.ws.receive_bytes(timeout=2)

    async def event(self, **event):
        await self.ws.send_json(event)
        return await self.ws.receive_json(timeout=2)

    async def touch(self, phase, x=70, width=240):
        return await self.event(type="touch", phase=phase, x=x, y=130, width=width, height=360)

    async def test_only_one_authenticated_local_client(self):
        for headers in ({}, {**self.auth, "Origin": "https://example.org"}):
            with self.assertRaises(aiohttp.WSServerHandshakeError) as error:
                await self.client.ws_connect(self.url + "/live", headers=headers)
            self.assertEqual(error.exception.status, 403)
        await self.connect()
        with self.assertRaises(aiohttp.WSServerHandshakeError) as error:
            await self.client.ws_connect(self.url + "/live", headers=self.auth)
        self.assertEqual(error.exception.status, 409)

    async def test_waiting_viewer_gets_first_native_frame_but_no_early_control(self):
        state = self.service.file.parent / "startup"
        screen = Screen()
        running = asyncio.create_task(session(self.device, screen, state_dir=state))
        waiting = state / "wireless-viewer.json"
        active = state / "wireless-session.json"
        try:
            async with asyncio.timeout(3):
                while not waiting.exists():
                    await asyncio.sleep(.01)
            grant = json.loads(waiting.read_text())
            url = f"http://127.0.0.1:{grant['port']}/sessions/{grant['id']}"
            headers = {"Authorization": "Bearer " + grant["token"]}
            self.ws = await self.client.ws_connect(url + "/live", headers=headers)
            self.addAsyncCleanup(self.ws.close)
            self.assertEqual((await self.touch("down"))["type"], "rejected")
            async with self.client.get(url + "/ops", headers=headers) as response:
                self.assertEqual(response.status, 403)
            self.assertFalse(active.exists())
            self.assertFalse(self.device.events)
            burst = list(encode([Image.new("RGB", (240, 360))] * 36))
            self.assertEqual(sum(unit.keyframe for unit in burst), 1)
            for unit in burst:
                screen.video(unit)
            self.assertEqual((await self.ws.receive_json(timeout=2))["type"], "ready")
            self.assertEqual(json.loads(active.read_text()), grant)
            self.assertFalse(waiting.exists())
            for unit in burst:
                packet = await self.ws.receive_bytes(timeout=2)
                self.assertEqual(packet, bytes([unit.keyframe]) + unit.data)
            self.assertEqual((await self.touch("down"))["phase"], "down")
        finally:
            screen.close()
            await asyncio.wait_for(running, 3)
        self.assertEqual(self.device.events[-1], (TOUCH, EMPTY))
        self.assertFalse(active.exists())
        self.assertFalse(waiting.exists())

    async def test_native_packets_are_byte_identical(self):
        self.assertEqual(await self.connect(), b"\x01" + self.units[0].data)
        for unit in self.units[1:]:
            self.screen.video(unit)
            self.assertEqual(await self.ws.receive_bytes(timeout=2), b"\x00" + unit.data)
        self.assertFalse(self.device.events)

    async def test_cancel_before_mirroring_revokes_waiting_viewer(self):
        await self.service.close()
        self.screen = Screen()
        self.service = Access(Phone(self.device, self.screen), self.service.file.parent)
        self.addAsyncCleanup(self.service.close)
        await self.service.enable(wait_for_video=True)
        grant = json.loads(self.service.viewer_file.read_text())
        url = f"http://127.0.0.1:{grant['port']}/sessions/{grant['id']}/live"
        headers = {"Authorization": "Bearer " + grant["token"]}
        async with self.client.ws_connect(url, headers=headers) as ws:
            await asyncio.wait_for(self.service.close(), 3)
            self.assertEqual((await ws.receive(timeout=2)).type, aiohttp.WSMsgType.CLOSE)
        self.assertFalse(self.service.viewer_file.exists())
        self.assertFalse(self.service.file.exists())
        self.assertIsNone(self.screen.forward)
        self.assertFalse(self.device.events)

    async def test_initial_handshake_preserves_native_video_once(self):
        # A mounted checkout under WSL can spend the entire startup window
        # loading the HTTP client. Model an early viewer on the media clock
        # without changing asyncio's real network deadlines.
        with patch("airplay.time") as clock:
            clock.monotonic.return_value = self.screen.updated + .10
            self.screen.video(self.units[1])
            self.assertEqual(await self.connect(), b"\x01" + self.units[0].data)
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b"\x00" + self.units[1].data)
        self.assertFalse(self.screen.take_startup())
        self.screen.video(self.units[2])
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b"\x00" + self.units[2].data)

    def test_initial_handshake_has_a_frame_limit(self):
        for _ in range(12):
            self.screen.video(self.units[1])
        self.assertIsNone(self.screen.startup)
        self.assertFalse(Video(self.screen).direct)

    def test_native_startup_packets_expire_after_a_quarter_second(self):
        first = self.screen.updated
        with patch("airplay.time") as clock:
            clock.monotonic.return_value = first + .10
            self.screen.video(self.units[1])
            self.assertEqual(self.screen.startup, [unit.data for unit in self.units[:2]])
            clock.monotonic.return_value = first + .251
            self.assertEqual(self.screen.take_startup(), [])

    async def test_late_join_starts_decodable_and_switches_at_next_idr(self):
        self.screen.video(self.units[1])
        self.screen.startup_until = 0
        first = await self.connect()
        self.assertIsNone(self.screen.startup)
        self.assertEqual(first[0], 1)
        decoder = av.CodecContext.create("h264", "r")
        decoder.thread_count = 1
        self.assertEqual(decoder.decode(av.Packet(first[1:]))[0].height, 360)
        self.screen.video(self.units[2])
        delta = await self.ws.receive_bytes(timeout=2)
        self.assertEqual(decoder.decode(av.Packet(delta[1:]))[0].width, 240)
        await self.ws.send_json({"type": "resync"})
        self.assertEqual((await self.ws.receive_bytes(timeout=2))[0], 1)
        self.screen.video(self.units[0])
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b"\x01" + self.units[0].data)

    def test_slow_consumer_discards_dependent_frames(self):
        video = Video(self.screen)
        for _ in range(25):
            video.forward(self.units[1])
        self.assertFalse(video.direct)
        self.assertFalse(video.pending)
        video.forward(self.units[0])
        self.assertEqual(list(video.pending), [(True, self.units[0].data)])

    def test_initial_burst_stays_bounded(self):
        video = Video(Screen())
        video.forward(self.units[0])
        for _ in range(120):
            video.forward(self.units[1])
        self.assertFalse(video.direct)
        self.assertFalse(video.pending)
        self.assertEqual(video.queued_bytes, 0)
        video.forward(self.units[0])
        self.assertTrue(video.direct)
        self.assertFalse(video.priming)

    async def test_touch_reaches_device_before_up_and_excludes_cli_writes(self):
        await self.connect()
        self.assertEqual((await self.touch("down"))["phase"], "down")
        self.assertEqual(len(self.device.events), 1)
        self.assertEqual((await self.touch("move", 90))["phase"], "move")
        self.assertEqual(len(self.device.events), 2)
        self.assertNotEqual(self.device.events[0], self.device.events[1])
        async with self.client.post(self.url + "/op", headers=self.auth,
                                    json={"op": "nav.home", "kw": {}}) as response:
            self.assertEqual(response.status, 409)
        self.screen.video(self.units[1])
        self.assertEqual((await self.ws.receive_bytes(timeout=2))[1:], self.units[1].data)
        self.assertEqual((await self.touch("up", 90))["phase"], "up")
        self.assertEqual(self.device.events[-1], (TOUCH, EMPTY))
        self.assertFalse(self.service.live.busy)

    async def test_lift_on_blur_invalid_dimensions_disconnect_and_expiry(self):
        await self.connect()
        for cancel in ("blur", "resize", "disconnect", "expiry"):
            await self.touch("down")
            self.assertNotEqual(self.device.events[-1], (TOUCH, EMPTY))
            if cancel == "blur":
                await self.event(type="release")
            elif cancel == "resize":
                self.assertEqual((await self.touch("move", width=230))["type"], "rejected")
            elif cancel == "disconnect":
                live = self.service.live
                await self.ws.close()
                await asyncio.wait_for(live.finished.wait(), 2)
                await self.connect()
            else:
                await asyncio.wait_for(self.service.close(), 3)
                self.assertIsNone(self.screen.forward)
            self.assertEqual(self.device.events[-1], (TOUCH, EMPTY))

    async def test_cli_writer_owns_input_until_done(self):
        await self.connect()
        self.service.writing = True
        self.assertEqual((await self.touch("down"))["type"], "rejected")
        self.assertFalse(self.device.events)
        self.service.writing = False
        await self.event(type="key", key="a", modifiers=8)
        self.assertEqual(self.device.events, [(KEYBOARD, key_report("a", 8)), (KEYBOARD, IDLE)])

    async def test_closing_transport_during_video_lifts_contact(self):
        await self.connect()
        await self.touch("down")
        live = self.service.live
        with patch("live.web.WebSocketResponse.send_bytes", side_effect=ConnectionResetError):
            self.screen.video(self.units[1])
            await asyncio.wait_for(live.finished.wait(), 2)
        self.assertIsNone(self.screen.forward)
        self.assertEqual(self.device.events[-1], (TOUCH, EMPTY))
