"""Local preview smoke tests. Only synthetic media, never a real AirPlay listener."""
import asyncio
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
import av
from aiohttp import WSMsgType
from watch import DesktopWatch, Watch, chrome_path
from windows_devices import Directory
from digitizer import TOUCH, EMPTY
from reports import HOME, KEYBOARD, IDLE, key_report, keys
from pylibairplay import Codec


class FakeKeyboard:
    def __init__(self, *, touch, home=False):
        self.touch = touch
        self.active_id = None
        self.sent = []
        self.targeted = []
        self.peers = {"one"}
        self.home_peers = {"one"} if home else set()
        self.stopped = asyncio.Event()

    async def create(self):
        pass

    async def advertise(self):
        pass

    def clients(self):
        return {KEYBOARD: self.peers, TOUCH: self.peers, HOME: self.home_peers}

    async def send(self, rid, report):
        self.sent.append((rid, report))

    async def send_to(self, peer, rid, report):
        if peer not in self.clients()[rid]:
            raise ConnectionError
        self.targeted.append((peer, rid, report))
        await self.send(rid, report)

    def stop(self):
        self.stopped.set()


async def worker_fixture(screen, ready, **options):
    """Run in an isolated worker with synthetic frames and no real radio."""
    import time
    screen.frame = av.VideoFrame(270 * screen.slot, 540 * screen.slot, "yuv420p")
    for i, plane in enumerate(screen.frame.planes):
        plane.update(bytes([50 * screen.slot if not i else 128]) * plane.buffer_size)
    screen.count = 1
    screen.updated = time.monotonic()
    screen.first_frame.set()
    screen.published.set()
    await ready(screen, options["name"], "0000")


class TestDirectory(unittest.TestCase):
    def test_local_profiles_are_explicit_and_reconnect_is_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"
            book = Directory(path)
            book.save(2, " Personal ", "device-id")
            item, = book.public()
            key = item["id"]
            self.assertEqual(item, {"name":"Personal", "id":key, "slot":2, "control":True})
            self.assertNotIn("device-id", path.read_text())
            for name in ("personal", "\n", "x" * 41, "a\0b", {}):
                with self.assertRaises(ValueError):
                    book.save(1, name, None)
            book = Directory(path)
            self.assertIsNone(book.owner(key))
            book.edit(key, "Work")
            self.assertEqual(Directory(path).public()[0]["name"], "Work")
            book.reconnect(3, key)
            with self.assertRaises(ValueError):
                book.reconnect(1, key)
            with self.assertRaises(ValueError):
                book.associate(1, "device-id")
            with self.assertRaises(ValueError):
                book.edit(key, None, remove=True)
            del book.sessions[3]
            book.edit(key, None, remove=True)
            self.assertEqual(Directory(path).public(), [])

    def test_damaged_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"
            path.write_text("invalid")
            book = Directory(path)
            self.assertTrue(book.read_error)
            with self.assertRaises(ValueError):
                book.save(1, "New phone", None)
            self.assertEqual(path.read_text(), "invalid")
            self.assertFalse(book.sessions)


class TestBluetoothTargets(unittest.IsolatedAsyncioTestCase):
    async def test_picker_rejects_stale_connection_and_blocks_wrong_saved_phone(self):
        from controls import PreviewRadio
        radio = PreviewRadio()
        first = await radio.open(FakeKeyboard, 1)
        second = await radio.open(FakeKeyboard, 2)
        radio.keyboard.peers.add("two")
        radio.keyboard.device_name = AsyncMock(side_effect=lambda p: "Friendly " + p)
        self.assertEqual(first.refresh(), "ambiguous")
        await radio.resolve_names()
        options = {row["name"]:row["value"] for row in first.choices()}
        token = options["Friendly two"]
        self.assertTrue(first.choose(token))
        self.assertIsNone(first.refresh())
        old_offer = first.offer
        radio.keyboard.peers.remove("two")
        self.assertEqual(first.refresh(), "changed")
        radio.keyboard.peers.add("two")
        self.assertFalse(first.choose(token))
        self.assertFalse(first.confirm(old_offer))
        new = next(row["value"] for row in first.choices() if row["name"] != "Friendly one")
        self.assertTrue(first.choose(new))
        self.assertIsNone(first.refresh())
        self.assertTrue(first.confirm(first.offer))
        self.assertFalse(second.choose(new))
        self.assertEqual(first.bound, "two")
        radio.directory.save(1, "Work", first.bound)
        self.assertFalse(first.choose(options["Friendly one"]))
        first.stop()
        key = radio.directory.sessions.pop(1)
        radio.directory.reconnect(2, key)
        radio.keyboard.peers.remove("two")
        self.assertEqual(second.refresh(), "saved_offline")
        self.assertFalse(second.confirm(old_offer))
        self.assertFalse(radio.keyboard.targeted)
        second.stop()

    @unittest.skipUnless(sys.platform == "win32", "Windows Bluetooth API")
    async def test_notify_uses_exact_subscription_and_never_broadcasts(self):
        from windows_ble import Keyboard, GattCommunicationStatus, GattSessionStatus

        def client(peer):
            return SimpleNamespace(session=SimpleNamespace(
                session_status=GattSessionStatus.ACTIVE, device_id=SimpleNamespace(id=peer)))
        first, second = client("a"), client("b")
        notify = AsyncMock(return_value=SimpleNamespace(status=GattCommunicationStatus.SUCCESS))
        char = SimpleNamespace(subscribed_clients=[first, second], notify_value_async=notify)
        keyboard = Keyboard(touch=True, home=True)
        keyboard.inputs = {KEYBOARD:char}
        keyboard.active_id = "a"
        # Preserve the single-client guard for CLI input.
        with self.assertRaises(RuntimeError):
            await keyboard.send(KEYBOARD, IDLE)
        await keyboard.send_to("b", KEYBOARD, IDLE)
        notify.assert_awaited_once_with(IDLE, second)
        char.subscribed_clients = [first]
        with self.assertRaises(RuntimeError):
            await keyboard.send_to("b", KEYBOARD, IDLE)
        char.subscribed_clients = [first, client("a")]
        with self.assertRaises(RuntimeError):
            await keyboard.send_to("a", KEYBOARD, IDLE)
        self.assertEqual(notify.await_count, 1)

    async def test_only_one_slot_can_claim_the_same_offer_candidate(self):
        from controls import PreviewRadio
        radio = PreviewRadio()
        one, two = await asyncio.gather(radio.open(FakeKeyboard), radio.open(FakeKeyboard))
        self.assertIsNone(one.refresh())
        self.assertIsNone(two.refresh())
        self.assertTrue(one.confirm(one.offer))
        self.assertFalse(two.confirm(two.offer))
        self.assertEqual(two.refresh(), "in_use")
        with self.assertRaises(RuntimeError):
            await two.send(KEYBOARD, IDLE)
        one.stop()
        self.assertIsNone(two.refresh())
        self.assertTrue(two.confirm(two.offer))
        with self.assertRaises(RuntimeError):
            await one.send(KEYBOARD, IDLE)
        two.stop()
        self.assertIsNone(radio.keyboard)


class TestWorker(unittest.IsolatedAsyncioTestCase):
    def test_installed_worker_uses_the_packaged_executable(self):
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(DesktopWatch(make_device=FakeKeyboard).command(2),
                             [sys.executable, "--worker", "2"])

    async def test_receiver_process_failure_leaves_other_stream_and_bluetooth_running(self):
        children = []
        create = asyncio.create_subprocess_exec

        async def synthetic(executable, *args, **kwargs):
            # Keep the real entry point and pipe handles. Substitute just
            # the network listener before running the preview script.
            fixture = ("import airplay,runpy,sys; "
                       "from wireless_iphone.test_watch import worker_fixture; "
                       "airplay.serve=worker_fixture; sys.argv.pop(0); "
                       "runpy.run_path(sys.argv[0],run_name='__main__')")
            kwargs["env"] = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
            proc = await create(executable, *args[:-2], "-c", fixture, *args[-2:], **kwargs)
            children.append(proc)
            return proc

        keyboard = FakeKeyboard(touch=True, home=True)
        watch = DesktopWatch(make_device=lambda **kwargs: keyboard)
        origin, ticket = (await watch.start()).split("/#")
        self.addAsyncCleanup(watch.stop)
        with patch("watch.asyncio.create_subprocess_exec", synthetic):
            async with aiohttp.ClientSession() as http, asyncio.timeout(16):
                async def start(path, width):
                    ws = await http.ws_connect(origin+path, origin=origin)
                    await ws.send_str(ticket)
                    self.assertEqual((await ws.receive_json())["state"], "idle")
                    await ws.send_str("start")
                    frame = offer = None
                    while not (frame and offer):
                        msg = await ws.receive()
                        if msg.type == WSMsgType.BINARY:
                            frame, = av.CodecContext.create("h264","r").decode(av.Packet(msg.data[1:]))
                            self.assertEqual(frame.width, width)
                        else:
                            event = msg.json()
                            self.assertNotIn(event.get("state"), {"failed", "ended", "stopping"})
                            offer = event.get("offer") or offer
                    await ws.send_str("displayed")
                    await ws.send_json({"type":"enable","width":width,"height":2*width,"offer":offer})
                    grant = (await ws.receive_json())["grant"]
                    self.assertTrue(grant)
                    return ws, grant

                first, _ = await start("/video", 270)
                keyboard.peers.add("two")
                keyboard.home_peers.add("two")
                second, grant = await start("/video/2", 540)
                self.assertEqual(len(children), 2)
                self.assertNotEqual(children[0].pid, children[1].pid)
                children[0].kill()
                while (await first.receive_json()).get("state") != "failed":
                    pass
                await second.send_json({"type":"home","grant":grant})
                self.assertEqual((await second.receive_json())["ack"], grant)
                self.assertEqual(keyboard.targeted, [("two", HOME, b"\x01"), ("two", HOME, b"\x00")])
                await second.send_str("stop")
                self.assertEqual((await second.receive_json())["state"], "ended")
                self.assertEqual(children[1].returncode, 0)
                self.assertTrue(keyboard.stopped.is_set())
                await second.close()
                await first.close()


class TestWatch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stop_stream = asyncio.Event()
        self.script_requested = asyncio.Event()
        self.sent = asyncio.Event()
        self.seen = asyncio.Event()
        self.rx_count = 0
        self.script = ""
        self.auto_start = True
        self.watch = Watch(self.simulate)
        self.watch.stats = False
        original_page = self.watch.page
        async def page(req):
            response = await original_page(req)
            if req.path != "/watch.js":
                return response
            self.script_requested.set()
            script = self.script.encode()
            if self.auto_start:
                script += b"""
                const launch = setInterval(() => {
                  if (phase !== "idle") return;
                  clearInterval(launch);
                  byId("again").click();
                }, 20);
                """
            start = b"else connect();"
            self.assertEqual(response.body.count(start), 1)
            response.body = response.body.replace(start, start + b"\nif (slot === 1) {\n" + script + b"\n}")
            return response
        self.watch.page = page
        self.url = await self.watch.start()
        self.origin, self.auth = self.url.split("/#")
        self.http = aiohttp.ClientSession()

    async def asyncTearDown(self):
        await self.http.close()
        await self.watch.stop()

    async def simulate(self, screen, ready):
        self.screen = screen
        self.rx_count += 1
        # The first frame precedes browser subscription, as on a fast connection.
        frame = av.VideoFrame(270, 540, "yuv420p")
        for idx, plane in enumerate(frame.planes):
            plane.update(bytes([82 if idx == 0 else 128]) * plane.buffer_size)
        if self.direct:
            enc = av.CodecContext.create("libx264", "w")
            enc.width, enc.height = frame.width, frame.height
            enc.pix_fmt = "yuv420p"
            enc.time_base = Fraction(1, 30)
            enc.options = {"tune":"zerolatency", "preset":"ultrafast"}
            packet, = enc.encode(frame)
            screen.video(SimpleNamespace(codec=Codec.H264,keyframe=True,data=bytes(packet)))
        else:
            screen.frame = frame
            screen.count = 1
            screen.first_frame.set()
            screen.updated = asyncio.get_running_loop().time()
        task = asyncio.create_task(ready(screen, "Test phone", "0000"))
        try:
            self.sent.set()
            if self.watch.stats and self.direct:
                # Simulate motion across several GOPs. Exercise the full path
                # from native H.264 packets through the Chrome canvas.
                for idx in range(36):
                    await asyncio.sleep(.04)
                    frame = av.VideoFrame(270, 540, "yuv420p")
                    shade = 210 if (idx // 4) % 2 else 40
                    for n, plane in enumerate(frame.planes):
                        plane.update(bytes([128 if n else shade]) * plane.buffer_size)
                    frame.pts = idx + 1
                    packet, = enc.encode(frame)
                    screen.video(SimpleNamespace(codec=Codec.H264, keyframe=packet.is_keyframe,
                                                 data=bytes(packet)))
            await self.stop_stream.wait()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def channel(self, auth=None, slot=1):
        path = f"/video/{slot}" if slot != 1 else "/video"
        ws = await self.http.ws_connect(self.origin+path, origin=self.origin)
        await ws.send_str(self.auth if auth is None else auth)
        return ws

    async def test_access_and_lifecycle(self):
        async with self.http.get(self.origin) as res:
            self.assertEqual(res.status, 200)
            self.assertNotIn(self.auth, await res.text())
            self.assertEqual(res.headers["Cache-Control"], "no-store")
        async with self.http.get(self.origin+"/watch.py") as res:
            self.assertEqual(res.status, 404)
        async with self.http.get(self.origin, headers={"Host":"unrelated.invalid"}) as res:
            self.assertEqual(res.status, 403)
        with self.assertRaises(aiohttp.WSServerHandshakeError):
            await self.http.ws_connect(self.origin+"/video",origin="https://unrelated.invalid")
        wrong = await self.channel("invalid")
        self.assertEqual((await wrong.receive()).type, WSMsgType.CLOSE)
        self.assertEqual(self.rx_count, 0)
        ws = await self.channel()
        self.assertEqual((await ws.receive_json())["state"], "idle")
        self.assertEqual(self.rx_count, 0)
        await ws.send_str("start")
        self.assertEqual((await ws.receive_json())["state"],"starting")
        self.assertEqual((await ws.receive_json())["state"],"ready")
        frame = await ws.receive_bytes(timeout=5)
        self.assertEqual(frame[0], 1)
        decoded = av.CodecContext.create("h264","r").decode(av.Packet(frame[1:]))
        self.assertEqual((decoded[0].width,decoded[0].height),(270,540))
        second = await self.channel()
        self.assertEqual((await second.receive()).type,WSMsgType.CLOSE)
        self.stop_stream.set()
        self.assertEqual((await ws.receive_json())["state"],"disconnected")
        self.stop_stream.clear()
        await ws.send_str("start")
        self.assertEqual((await ws.receive_json())["state"],"starting")
        self.assertEqual((await ws.receive_json())["state"],"ready")
        self.assertEqual(self.rx_count,2)
        await ws.send_str("tap")
        await asyncio.wait_for(ws.close(),5)
        await asyncio.wait_for(self.watch.closed.wait(),5)

    direct = False

    def fake_radio(self):
        def create(**kw):
            self.device = FakeKeyboard(**kw)
            return self.device
        self.watch.make_device = create

    async def active_view(self):
        self.fake_radio()
        ws = await self.channel()
        self.assertEqual((await ws.receive_json())["state"], "idle")
        self.assertFalse(hasattr(self, "device"))
        await ws.send_str("start")
        self.assertEqual((await ws.receive_json())["state"], "starting")
        ready = frame = False
        while not (ready and frame):
            msg = await ws.receive(timeout=3)
            if msg.type == WSMsgType.BINARY:
                frame = True
            elif msg.json().get("control") == "ready":
                ready = True
                self.offer = msg.json()["offer"]
        enable = {"type":"enable","width":270,"height":540,"offer":self.offer}
        await ws.send_json(enable)
        self.assertIsNone((await ws.receive_json())["grant"])
        await ws.send_str("displayed")
        await ws.send_json(enable)
        grant = (await ws.receive_json())["grant"]
        self.assertTrue(grant)
        return ws, grant

    async def test_stop_session_releases_input_before_restart(self):
        ws, grant = await self.active_view()
        await ws.send_json({"type":"touch","phase":"down","x":135,"y":270,
                            "width":270,"height":540,"grant":grant})
        self.assertEqual((await ws.receive_json())["ack"], grant)
        await ws.send_str("stop")
        self.assertEqual((await ws.receive_json(timeout=3))["state"], "ended")
        self.assertTrue(self.device.stopped.is_set())
        self.assertTrue(self.screen.ended.is_set())
        self.assertEqual(self.device.sent[-1], (TOUCH, EMPTY))
        previous = self.device
        await ws.send_str("start")
        self.assertEqual((await ws.receive_json())["state"], "starting")
        while True:
            msg = await ws.receive(timeout=3)
            if msg.type == WSMsgType.TEXT and msg.json().get("control") == "ready":
                break
        await ws.send_json({"type":"home","grant":grant})
        await ws.send_str("stop")
        self.assertEqual((await ws.receive_json(timeout=3))["state"], "ended")
        self.assertIsNot(self.device, previous)
        self.assertFalse(self.device.sent)
        await ws.close()

    async def test_second_channel_needs_primary_ticket_and_exclusive_slot(self):
        orphan = await self.channel(slot=2)
        self.assertEqual((await orphan.receive()).type, WSMsgType.CLOSE)
        primary = await self.channel()
        self.assertEqual((await primary.receive_json())["state"], "idle")
        bad = await self.channel("incorrect", slot=2)
        self.assertEqual((await bad.receive()).type, WSMsgType.CLOSE)
        second = await self.channel(slot=2)
        self.assertEqual((await second.receive_json())["state"], "idle")
        duplicate = await self.channel(slot=2)
        self.assertEqual((await duplicate.receive()).type, WSMsgType.CLOSE)
        await primary.close()
        await second.send_json({"type": "devices"})
        self.assertEqual((await second.receive_json(timeout=3))["devices"], [])
        third = await self.channel(slot=3)
        self.assertEqual((await third.receive_json())["state"], "idle")
        await third.close()
        await second.close()
        # The last visible tab may close just before a new socket connects.
        replacement = await self.channel(slot=4)
        self.assertEqual((await replacement.receive_json())["state"], "idle")
        await replacement.close()
        self.assertEqual(self.rx_count, 0)

    async def test_view_only_profile_can_be_removed_without_changing_bluetooth(self):
        ws = await self.channel()
        await ws.receive_json()
        await ws.send_str("start")
        await ws.receive_json()
        await ws.receive_json()
        await ws.receive_bytes(timeout=3)
        await ws.send_str("displayed")
        await ws.send_json({"type":"save", "name":"View only"})
        item, = (await ws.receive_json())["devices"]
        self.assertFalse(item["control"])
        remove = {"type":"remove", "id":item["id"]}
        await ws.send_json(remove)
        self.assertIn("deviceError", await ws.receive_json())
        await ws.send_str("stop")
        self.assertEqual((await ws.receive_json())["state"], "ended")
        await ws.send_json(remove)
        self.assertEqual((await ws.receive_json())["devices"], [])
        self.assertIsNone(self.watch.radio.keyboard)
        await ws.close()

    async def test_save_reconnect_and_confirm_again(self):
        ws, grant = await self.active_view()
        await ws.send_json({"type":"save", "name":"Personal"})
        item, = (await ws.receive_json())["devices"]
        self.assertTrue(item["control"])
        other = await self.channel(slot=2)
        await other.receive_json()
        await other.send_json({"type":"save", "name":"Without picture"})
        self.assertIn("deviceError", await other.receive_json())
        reconnect = {"type":"start", "id":item["id"]}
        await other.send_json(reconnect)
        self.assertTrue((await other.receive_json())["startRejected"])
        await ws.send_str("stop")
        self.assertIsNone((await ws.receive_json())["devices"][0]["slot"])
        await other.send_json(reconnect)
        self.assertEqual((await other.receive_json())["devices"][0]["slot"], 2)
        frame = offer = None
        async with asyncio.timeout(4):
            while not (frame and offer):
                msg = await other.receive()
                if msg.type == WSMsgType.BINARY:
                    frame = True
                elif msg.json().get("control") == "ready":
                    self.assertFalse(msg.json()["grant"])
                    offer = msg.json()["offer"]
        await other.send_str("displayed")
        await other.send_json({"type":"home", "grant":grant})
        enable = {"type":"enable","width":270,"height":540}
        await other.send_json({**enable,"offer":self.offer})
        self.assertIsNone((await other.receive_json())["grant"])
        await other.send_json({**enable,"offer":offer})
        self.assertTrue((await other.receive_json())["grant"])
        self.assertFalse(self.device.sent)
        await ws.close()
        await other.close()

    async def start_second(self, initial):
        ws = await self.channel(slot=2)
        self.assertEqual((await ws.receive_json())["state"], "idle")
        await ws.send_str("start")
        self.assertEqual((await ws.receive_json())["state"], "starting")
        control = frame = False
        while not (control and frame):
            msg = await ws.receive(timeout=3)
            if msg.type == WSMsgType.BINARY:
                frame = True
            elif msg.json().get("control") == initial:
                control = True
        await ws.send_str("displayed")
        return ws

    async def test_two_sessions_target_only_their_own_phone(self):
        first, grant1 = await self.active_view()
        radio = self.device
        second = await self.start_second("in_use")
        self.assertIs(self.device, radio)
        radio.peers.add("two")
        radio.home_peers.add("two")
        offer2 = (await second.receive_json(timeout=2))["offer"]
        self.assertNotEqual(self.offer, offer2)
        enable = {"type":"enable","width":270,"height":540}
        await second.send_json({**enable, "offer":self.offer})
        self.assertIsNone((await second.receive_json())["grant"])
        await second.send_json({**enable, "offer":offer2})
        grant2 = (await second.receive_json())["grant"]
        self.assertTrue(grant2)
        self.assertNotEqual(grant1, grant2)
        await first.send_json({"type":"home","grant":grant2})
        await second.send_json({"type":"home","grant":grant1})
        await first.send_json({"type":"touch","phase":"down","x":35,"y":50,
                               "width":270,"height":540,"grant":grant1})
        self.assertEqual((await first.receive_json(timeout=2))["ack"], grant1)
        await second.send_json({"type":"home","grant":grant2})
        self.assertEqual((await second.receive_json(timeout=2))["ack"], grant2)
        self.assertEqual(radio.targeted[-2:], [("two",HOME,b"\x01"),("two",HOME,b"\x00")])
        await first.send_str("stop")
        self.assertEqual((await first.receive_json(timeout=3))["state"], "ended")
        self.assertFalse(radio.stopped.is_set())
        self.assertEqual(radio.targeted[-1], ("one",TOUCH,EMPTY))
        self.assertTrue(all((peer,rid) in {("one",TOUCH),("two",HOME)}
                            for peer,rid,_ in radio.targeted))
        await second.send_json({"type":"key","key":"C","grant":grant2})
        self.assertEqual((await second.receive_json(timeout=2))["ack"], grant2)
        self.assertEqual(radio.targeted[-2:], [("two",KEYBOARD,key_report("C")),("two",KEYBOARD,IDLE)])
        await first.send_str("start")
        self.assertEqual((await first.receive_json())["state"], "starting")
        while True:
            message = await first.receive(timeout=3)
            if message.type == WSMsgType.TEXT and message.json().get("control") == "ready":
                self.assertNotEqual(message.json()["offer"], self.offer)
                break
        await first.send_json({"type":"home","grant":grant1})
        await second.send_str("stop")
        self.assertEqual((await second.receive_json(timeout=3))["state"], "ended")
        self.assertFalse(radio.stopped.is_set())
        await first.close()
        await asyncio.wait_for(radio.stopped.wait(), 3)
        self.assertEqual(radio.targeted[-1], ("two",KEYBOARD,IDLE))
        await second.close()

    async def test_unmatched_and_replaced_bluetooth_clients_require_fresh_confirmation(self):
        first, grant = await self.active_view()
        second = await self.start_second("in_use")
        self.device.peers.update(["two", "extra"])
        state = await second.receive_json(timeout=3)
        self.assertEqual(state["control"], "ambiguous")
        self.assertIsNone(state["offer"])
        self.device.peers.remove("extra")
        old = (await second.receive_json(timeout=3))["offer"]
        self.device.peers.remove("two")
        self.device.peers.add("replacement")
        await second.send_json({"type":"enable","offer":old,"width":270,"height":540})
        changed = await second.receive_json(timeout=3)
        self.assertNotEqual(old, changed["offer"])
        self.assertIsNone(changed["grant"])
        self.device.peers.remove("one")
        self.assertEqual((await first.receive_json(timeout=3))["control"], "changed")
        await first.send_json({"type":"home","grant":grant})
        await first.close()
        await second.close()
        self.assertFalse(self.device.sent)

    async def test_legacy_audio_messages_cannot_change_mute_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.watch.preferences_path = Path(tmp) / "app" / "BetterMirroring.json"
            log = self.watch.log_path = Path(tmp) / "preview.log"
            ws = await self.channel()
            idle = await ws.receive_json()
            self.assertEqual(idle["theme"], "system")
            self.assertNotIn("audio", idle)
            await ws.send_str("start")
            self.assertEqual(await ws.receive_json(), {"state":"starting"})
            await ws.receive_json()
            await ws.receive_bytes()
            await ws.send_json({"type":"preferences", "theme":"dark", "audio":"iphone", "extra":"ignored"})
            await ws.send_str("stop")
            self.assertEqual((await ws.receive_json(timeout=3))["state"], "ended")
            self.assertEqual(json.loads(path.read_text()), {"theme":"dark"})
            self.assertEqual(Watch(preferences_path=path).options, {"theme":"dark"})
            await ws.send_str("start")
            self.assertEqual(await ws.receive_json(), {"state":"starting"})
            await ws.receive_json()
            self.assertEqual(log.read_text().count("start_mute"), 2)
            await ws.close()

    async def test_old_preferences_keep_only_valid_theme(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "BetterMirroring.json"
            for metadata in ({}, {"version": 2}):
                with self.subTest(metadata=metadata):
                    path.write_text(json.dumps({"theme":"dark", "audio":"iphone", **metadata}))
                    self.assertEqual(Watch(preferences_path=path).options, {"theme":"dark"})
            path.write_text('{"theme":"other","audio":"iphone"}')
            self.assertEqual(Watch(preferences_path=path).options, {"theme":"system"})

    async def test_disconnect_releases_control_and_reports_reason_before_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.watch.log_path = Path(tmp) / "preview.log"
            ws, grant = await self.active_view()
            await ws.send_json({"type":"touch","phase":"down","x":135,"y":270,
                                "width":270,"height":540,"grant":grant})
            self.assertEqual((await ws.receive_json())["ack"], grant)
            self.screen.close("video_lost")
            self.assertEqual((await ws.receive_json(timeout=2))["state"], "stopping")
            self.stop_stream.set()
            while True:
                event = await ws.receive_json(timeout=3)
                if "state" in event:
                    break
            self.assertEqual(event["state"], "video_lost")
            self.assertTrue(self.device.stopped.is_set())
            self.assertEqual(self.device.sent[-1], (TOUCH, EMPTY))
            text = log.read_text()
            for value in ("start_mute", "frame_displayed", "video_lost", "session_closed", "seconds="):
                self.assertIn(value, text)
            for secret in (grant, self.auth, self.watch.host, "Test phone", "0000", "touch"):
                self.assertNotIn(secret, text)
            self.stop_stream.clear()
            await ws.send_str("start")
            self.assertEqual((await ws.receive_json(timeout=2))["state"], "starting")
            await ws.close()

    async def test_start_failure_is_retryable_and_logging_is_best_effort(self):
        original = self.watch.receive
        async def fail(screen, ready):
            raise TimeoutError("private exception text")

        with tempfile.TemporaryDirectory() as tmp:
            log = self.watch.log_path = Path(tmp) / "preview.log"
            self.watch.receive = fail
            ws = await self.channel()
            await ws.receive_json()
            await ws.send_str("start")
            await ws.receive_json()
            self.assertEqual((await ws.receive_json(timeout=2))["state"], "startup_timeout")
            self.assertIn("startup_timeout", log.read_text())
            self.assertNotIn("private", log.read_text())
            self.watch.log_path = Path(tmp)  # Can't open a directory as a log.
            self.watch.receive = original
            await ws.send_str("start")
            await ws.receive_json()
            self.assertEqual((await ws.receive_json(timeout=2))["state"], "ready")
            await ws.close()

    async def test_stale_picture_cannot_rearm_until_displayed(self):
        ws, _ = await self.active_view()
        await ws.send_str("stale")
        self.assertIsNone((await ws.receive_json(timeout=2))["grant"])
        enable = {"type":"enable", "width":270, "height":540, "offer":self.offer}
        await ws.send_json(enable)
        self.assertIsNone((await ws.receive_json(timeout=2))["grant"])
        await ws.send_str("displayed")
        await ws.send_json(enable)
        self.assertTrue((await ws.receive_json(timeout=2))["grant"])
        await ws.close()

    async def test_log_rotates_without_storing_the_ticket(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.watch.log_path = Path(tmp) / "preview.log"
            with patch("watch.LOG_LIMIT", 1):
                self.watch.record("app_start")
                self.watch.record("window_connected")
                self.watch.record("window_disconnected")
            self.assertEqual(len(list(Path(tmp).iterdir())), 2)
            self.assertIn("window_disconnected", log.read_text())
            self.assertIn("window_connected", log.with_suffix(".log.1").read_text())
            self.assertNotIn(self.auth, log.read_text())

    async def test_stale_peer_and_no_replay(self):
        ws, grant = await self.active_view()
        await ws.send_json({"type":"release"})
        self.assertIsNone((await ws.receive_json())["grant"])
        await ws.send_json({"type":"enable","width":270,"height":540,"offer":self.offer})
        second = (await ws.receive_json())["grant"]
        self.assertNotEqual(grant, second)
        await ws.send_json({"type":"home","grant":grant})
        await ws.send_json({"type":"key","key":"x","grant":grant})
        await ws.send_json({"type":"key","key":"B","grant":second})
        self.assertEqual((await ws.receive_json())["ack"], second)
        self.assertEqual(self.device.sent, [(KEYBOARD,key_report("B")),(KEYBOARD,IDLE)])
        self.device.peers.add("two")
        self.assertEqual((await ws.receive_json(timeout=2))["control"], "changed")
        await ws.send_json({"type":"key","key":"y","grant":second})
        await ws.close()
        await asyncio.wait_for(self.device.stopped.wait(),2)
        self.assertEqual(len(self.device.sent), 2)

    async def test_home_without_subscription_uses_command_h(self):
        ws, grant = await self.active_view()
        self.device.home_peers.clear()
        await ws.send_json({"type":"home", "grant":grant})
        self.assertEqual((await ws.receive_json(timeout=3))["ack"], grant)
        self.assertEqual(self.device.sent, [(KEYBOARD, report) for report in keys("cmd+h")])
        await ws.close()

    async def test_home_delivery_error_releases_without_second_attempt(self):
        ws, grant = await self.active_view()
        send = self.device.send

        async def fail_after_press(rid, report):
            await send(rid, report)
            if rid == HOME and report == b"\x01":
                raise OSError("Delivery uncertain")

        self.device.send = fail_after_press
        await ws.send_json({"type":"home", "grant":grant})
        self.assertIsNone((await ws.receive_json(timeout=3))["grant"])
        self.assertEqual(self.device.sent, [(HOME, b"\x01"), (HOME, b"\x00")])
        await ws.close()

    async def test_home_during_drag_releases_touch_without_navigation(self):
        ws, grant = await self.active_view()
        await ws.send_json({"type":"touch","phase":"down","x":135,"y":270,
                            "width":270,"height":540,"grant":grant})
        self.assertEqual((await ws.receive_json(timeout=2))["ack"], grant)
        await ws.send_json({"type":"home", "grant":grant})
        self.assertIsNone((await ws.receive_json(timeout=2))["grant"])
        self.assertEqual(self.device.sent[-1], (TOUCH, EMPTY))
        self.assertTrue(all(rid == TOUCH for rid, _ in self.device.sent))
        await ws.close()

    async def test_expired_picture_releases_contact(self):
        ws, grant = await self.active_view()
        await ws.send_json({"type":"touch","phase":"down","x":135,"y":270,
                            "width":270,"height":540,"grant":grant})
        self.assertEqual((await ws.receive_json())["ack"], grant)
        self.screen.updated -= 80
        self.assertEqual((await ws.receive_json(timeout=2))["control"],"video")
        self.assertEqual(self.device.sent[-1], (TOUCH,EMPTY))
        await ws.close()

    async def chrome_gestures(self, actions):
        # The browser runs only against this synthetic receiver. No real
        # Bluetooth or host input is involved.
        self.fake_radio()
        self.script = """
        async function exercise() {
          const wait = async test => {
            for (let n=0; n<250; n++) {
              if (test()) return;
              await new Promise(r=>setTimeout(r, 20));
            }
            throw Error("timeout");
          };
          await wait(()=>displayed && link==="ready");
          const point = (type,x,y) => {
            const r=screenView.getBoundingClientRect();
            const s=Math.min(r.width/270,r.height/540);
            screenView.dispatchEvent(new PointerEvent(type, {isPrimary:true, pointerId:1,
              clientX:r.left+r.width/2+(x-.5)*270*s, clientY:r.top+r.height/2+(y-.5)*540*s}));
          };
          screenView.setPointerCapture=()=>{};
          point("click",.5,.5);
          byId("enable").click();
          await wait(()=>grant);
          const done = ()=>!queue.length && !inFlight;
        """ + actions + """
          window.dispatchEvent(new Event("blur"));
        }
        exercise();
        """
        await self.test_chrome_first_frame()
        return self.device.sent

    async def test_chrome_gestures(self):
        sent = await self.chrome_gestures("""
          point("pointerdown",.5,.5);
          point("pointerup",.5,.5);
          await wait(done);
          point("pointerdown",.5,.75);
          point("pointermove",.5,.5);
          point("pointerup",.5,.25);
          await wait(done);
          for(const key of ["A", "?", "Enter"]) screenView.dispatchEvent(new KeyboardEvent("keydown",{key}));
          await wait(done);
          point("pointerdown",.5,.5);
          await wait(done);
        """)
        self.assertEqual([r for i,r in sent if i==KEYBOARD],
                         [key_report("A"),IDLE,key_report("?"),IDLE,key_report("Enter"),IDLE])
        points = [struct.unpack_from("<HH",r,2) for i,r in sent if i==TOUCH and r[0]==1]
        self.assertEqual(len(points),5)
        for (x,y), expected in zip(points,[5000,7500,5000,2500,5000]):
            self.assertAlmostEqual(x,5000,delta=60)
            self.assertAlmostEqual(y,expected,delta=60)
        self.assertEqual(sent.count((TOUCH, EMPTY)),3)

    async def test_chrome_home_indicator(self):
        sent = await self.chrome_gestures("""
          const drag = async (x, y, toX, toY) => {
            point("pointerdown",x,y);
            point("pointermove",x+.001,y-.001);
            point("pointermove",toX,toY);
            point("pointerup",toX,toY);
            await wait(done);
          };
          await drag(.5,.985,.51,.75);  // Up from the visible bar.
          await drag(.5,.985,.8,.98);   // Horizontal app switch.
          await drag(.5,.985,.5,.999);  // Down.
          await drag(.1,.985,.1,.75);   // Beside the bar.
          await drag(.5,.955,.5,.75);   // Scroll above the bar.
          point("pointerdown",.1,.985); // Ordinary taps beside and above the bar.
          point("pointerup",.1,.985);
          await wait(done);
          point("pointerdown",.5,.96);
          point("pointerup",.5,.96);
          await wait(done);
          point("pointerdown",.5,.985);
          point("pointerup",.5,.70);    // Fast swipe with no intermediate move.
          await wait(done);
          point("pointerdown",.5,.985);
          await new Promise(resolve => setTimeout(resolve, 550));
          point("pointerup",.5,.70);    // A hold has already started in place.
          await wait(done);
          point("pointerdown",.5,.985); // Blur must discard the pending contact.
        """)
        gestures = []
        points = []
        for rid, report in sent:
            self.assertEqual(rid, TOUCH)
            if report == EMPTY:
                gestures.append(points)
                points = []
            elif report[0]:
                points.append(struct.unpack_from("<HH", report, 2))
        self.assertFalse(points)
        edge = round(10000 * 539 / 540)
        starts = [edge, 9850, 9850, 9850, 9550, 9850, 9600, edge, 9850]
        self.assertEqual(len(gestures), len(starts))
        for gesture, start in zip(gestures, starts):
            self.assertAlmostEqual(gesture[0][1], start, delta=30)
        self.assertAlmostEqual(gestures[0][0][0], 5000, delta=30)
        self.assertAlmostEqual(gestures[0][-1][1], 7500, delta=30)
        self.assertEqual(len(gestures[5]), 1)
        self.assertEqual(len(gestures[6]), 1)

    async def test_chrome_home_click_sends_one_button_press_per_release(self):
        sent = await self.chrome_gestures("""
          point("pointerdown",.5,.985);
          point("pointermove",.501,.984);
          await new Promise(resolve => setTimeout(resolve, 270));
          point("pointerup",.501,.984);
          await wait(done);
          point("pointerdown",.5,.999);
          point("pointerup",.5,.999);
          await wait(done);
          point("pointerdown",.5,.985); // A cancelled click must never fire.
          point("pointercancel",.5,.985);
        """)
        self.assertEqual(sent, [(HOME, b"\x01"), (HOME, b"\x00")] * 2)

    async def test_chrome_grid_keeps_home_swipe_and_keyboard_on_the_focused_card(self):
        sent = await self.chrome_gestures("""
          element("new").click();
          await wait(() => phones.get(2).info().available);
          const footer = root.querySelector("footer");
          if (layout !== "grid" || footer.getClientRects().length) return;
          point("pointerdown",.5,.985);
          point("pointerup",.5,.985);
          await wait(done);
          if (selected !== 1 || !host.classList.contains("focused")) return;
          point("pointerdown",.5,.985);
          point("pointermove",.5,.72);
          point("pointerup",.5,.72);
          await wait(done);
          screenView.dispatchEvent(new KeyboardEvent("keydown", {key:"G"}));
          await wait(done);
          element("grid").click();
          if (layout !== 1 || !footer.getClientRects().length || !grant) return;
        """)
        self.assertEqual([r for i,r in sent if i == HOME], [b"\x01", b"\x00"])
        self.assertEqual([r for i,r in sent if i == KEYBOARD], [key_report("G"), IDLE])
        points = [struct.unpack_from("<HH",r,2) for i,r in sent if i == TOUCH and r[0]]
        self.assertAlmostEqual(points[0][1], round(10000*539/540), delta=30)
        self.assertAlmostEqual(points[-1][1], 7200, delta=30)
        self.assertEqual(sent.count((TOUCH, EMPTY)), 1)
        self.assertEqual({peer for peer, _, _ in self.device.targeted}, {"one"})

    async def test_chrome_native_keyframe(self):
        self.direct = True
        await self.test_chrome_first_frame()

    async def test_chrome_session_toolbar(self):
        sent = await self.chrome_gestures("""
          if (byId("home").hidden || byId("action").textContent !== "Stop Control") return;
          if (screenView.getBoundingClientRect().bottom > byId("actions").getBoundingClientRect().top) return;
          if (byId("savePhone").hidden || byId("stop").getAttribute("aria-label") !== "Stop Session") return;
          byId("home").click();
          await wait(done);
          byId("action").click();
        """)
        self.assertEqual(sent, [(HOME, b"\x01"), (HOME, b"\x00")])

    async def test_chrome_settings_stop_and_start_again(self):
        self.fake_radio()
        self.auto_start = False
        self.script = """
        async function exerciseWindow() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 20));
          };
          await wait(() => phase === "idle");
          byId("gearButton").click();
          if (!settings.open || byId("preferences").hidden) return;
          if (settings.querySelector('[name="audio"]') || settings.querySelectorAll("fieldset").length !== 1) return;
          settings.querySelector('[value="dark"]').click();
          if (document.documentElement.style.colorScheme !== "dark") return;
          byId("setupTab").click();
          if (byId("setup").hidden || !byId("preferences").hidden) return;
          byId("done").click();
          byId("again").click();
          await wait(() => displayed && link === "ready");
          if (byId("pin").textContent || pairingCode || !byId("home").hidden) return;
          byId("detailsButton").click();
          if (!details.open || byId("output").textContent !== "Mute") return;
          if (byId("receiverName").textContent !== "Test phone") return;
          details.querySelector("button").click();
          byId("stop").click();
          await wait(() => phase === "ended");
          if (displayed || !byId("actions").hidden || byId("name").textContent) return;
          if (byId("startLabel").textContent !== "Start Again") return;
          byId("again").click();
          await wait(() => displayed && link === "ready");
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          byId("gearButton").click();
        }
        exerciseWindow();
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        self.assertEqual(self.watch.options, {"theme":"dark"})
        self.assertFalse(self.device.sent)

    async def test_chrome_pick_save_rename_and_reconnect(self):
        def create(**kwargs):
            self.device = FakeKeyboard(**kwargs)
            self.device.peers.add("two")
            self.device.home_peers.add("two")
            self.device.device_name = AsyncMock(side_effect=lambda peer: "Test " + peer)
            return self.device
        self.watch.make_device = create
        self.script = """
        async function devicesTest() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          const click = (parent, text) => [...element(parent).querySelectorAll("button")]
            .find(b => b.textContent === text).click();
          await wait(() => displayed && link === "ambiguous");
          byId("action").click();
          const picker = byId("target");
          await wait(() => picker.textContent.includes("Test two"));
          if (picker.value || !byId("enable").disabled) return;
          picker.value = [...picker.options].find(o => o.text.includes("Test two")).value;
          picker.dispatchEvent(new Event("change"));
          await wait(() => !byId("enable").disabled);
          byId("enable").click();
          await wait(() => grant);
          element("library").click();
          if (!directory.open || directory.offsetWidth !== innerWidth || directory.offsetHeight !== innerHeight) return;
          const statuses = () => [...directory.querySelectorAll("tbody tr")].map(
            row => [...row.cells].map(cell => cell.textContent).join("/")).join(",");
          if (statuses() !== "Viewing/Set up/Live,Control/Set up/On") return;
          click("openPhones", "Save Phone");
          element("deviceName").value = "Personal";
          element("confirmEdit").click();
          await wait(() => !editor.open && profileFor(1)?.control);
          if (byId("savePhone").getClientRects().length || directory.querySelectorAll("article").length !== 1) return;
          click("savedPhones", "Rename");
          element("deviceName").value = "Work";
          element("confirmEdit").click();
          await wait(() => !editor.open && phoneName(1) === "Work");
          element("doneDevices").click();
          byId("stop").click();
          await wait(() => phase === "ended");
          byId("devices").click();
          if (statuses() !== "Viewing/Set up/Offline,Control/Set up/Off") return;
          click("savedPhones", "Reconnect");
          await wait(() => displayed && link === "ready");
          if (phones.size !== 1 || grant || phoneName(1) !== "Work") return;
          byId("action").click();
          if (!picker.selectedOptions[0].text.includes("Work")) return;
          byId("enable").click();
          await wait(() => grant);
          byId("home").click();
          await wait(() => !inFlight);
          byId("action").click();
        }
        devicesTest();
        """
        self.expected_releases = 2
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        self.assertEqual(self.device.targeted, [("two",HOME,b"\x01"), ("two",HOME,b"\x00")])

    async def test_chrome_welcome_saved_target_and_directory_connect(self):
        self.fake_radio()
        self.auto_start = False
        self.watch.directory.save(1, "Studio", "one")
        self.watch.directory.sessions.clear()
        self.script = """
        async function welcomeTest() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          await wait(() => phase === "idle");
          const choice = byId("savedTarget");
          if (choice.value || byId("setupTarget").hidden || !element("views").hidden) return;
          choice.value = [...choice.options].find(o => o.text === "Studio").value;
          choice.dispatchEvent(new Event("change"));
          byId("again").click();
          await wait(() => displayed && link === "ready");
          if (grant || phoneName(1) !== "Studio" || !byId("savePhone").hidden) return;
          element("close1").click();
          element("confirmEdit").click();
          await wait(() => phase === "ended" && !element("close1").disabled);
          if (!element("views").hidden || phones.size !== 1) return;
          byId("devices").click();
          element("addDevice").click();
          await wait(() => displayed && link === "ready");
          if (profileFor(1) || grant || directory.open || phones.size !== 1) return;
          byId("savePhone").click();
          if (!editor.open) return;
          element("cancelEdit").click();
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          byId("action").click();
        }
        welcomeTest();
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        self.assertFalse(self.device.targeted)

    async def test_chrome_close_first_live_tab_keeps_second_and_reuses_empty_slot(self):
        self.fake_radio()
        self.auto_start = False
        self.script = """
        async function closeTest() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          const other = id => element("pane2").shadowRoot.getElementById(id);
          await wait(() => phase === "idle");
          byId("again").click();
          await wait(() => displayed && link === "ready");
          element("new").click();
          await wait(() => !other("again").disabled);
          other("again").click();
          await wait(() => !other("video").hidden);
          element("new").click();
          await wait(() => phones.get(3).info().available);
          element("close3").click();
          element("close1").click();
          if (!editor.open) return;
          element("cancelEdit").click();
          if (!displayed || phones.size !== 2) return;
          element("close1").click();
          element("confirmEdit").click();
          await wait(() => !phones.has(1));
          if (other("video").hidden || element("views").hidden || layout !== 2) return;
          element("new").click();
          await wait(() => phones.get(1).info().available);
          element("close1").click();
          await wait(() => other("action").textContent === "Enable Control");
          other("action").click();
          await wait(() => !other("enable").disabled);
          other("enable").click();
          await wait(() => !other("home").hidden);
          other("action").click();
        }
        if (!window.ranCloseTest) { window.ranCloseTest = true; closeTest(); }
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)

    async def test_chrome_grid_and_tabs_keep_independent_video_and_controls(self):
        self.fake_radio()
        async def two_phones(screen, ready):
            if screen.slot == 2:
                self.device.peers.add("two")
                self.device.home_peers.add("two")
            await self.simulate(screen, ready)
        self.watch.receive = two_phones
        self.script = """
        async function twoPhones() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          const other = id => element("pane2").shadowRoot.getElementById(id);
          await wait(() => displayed && link === "ready");
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          const original = grant;
          element("new").click();
          await wait(() => !other("again").disabled);
          if (!element("phones").classList.contains("grid")) return;
          other("again").click();
          await wait(() => !other("video").hidden && other("action").textContent === "Enable Control");
          if (other("stop").getClientRects().length || !other("openTile").getClientRects().length ||
              other("tileText").textContent !== "View only" || screenView.getBoundingClientRect().right >
              other("video").getBoundingClientRect().left) return;
          const rect = other("video").getBoundingClientRect();
          other("video").dispatchEvent(new MouseEvent("click", {
            clientX:rect.left+rect.width/2, clientY:rect.top+rect.height/2}));
          if (layout !== 2 || !host.hidden || other("control").open || !other("stop").getClientRects().length) return;
          other("action").click();
          other("enable").click();
          await wait(() => !other("home").hidden);
          if (grant !== original || other("video").width !== 270) return;
          element("tab1").click();
          if (!element("pane2").hidden || root.activeElement !== screenView) return;
          screenView.dispatchEvent(new KeyboardEvent("keydown", {key:"X"}));
          await wait(() => !inFlight);
          element("tab2").click();
          if (!host.hidden || element("pane2").shadowRoot.activeElement !== other("video")) return;
          other("home").click();
          await new Promise(r => setTimeout(r, 180));
          element("grid").click();
          if (grant !== original || host.hidden || element("pane2").hidden) return;
          if (!element("pane2").classList.contains("focused") || host.classList.contains("focused")) return;
          if (other("tileText").textContent !== "Control on") return;
          element("library").click();
          if (directory.querySelectorAll(".deviceCard").length !== 2) return;
          element("doneDevices").click();
          if (layout !== "grid" || !grant) return;
          other("openTile").click();
          if (layout !== 2) return;
          other("stop").click();
          await wait(() => !other("again").disabled);
          element("close2").click();
          if (element("views").hidden || !displayed || grant !== original || layout !== 1) return;
          byId("home").click();
          await wait(() => !inFlight);
          byId("action").click();
        }
        twoPhones();
        """
        self.expected_releases = 2
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        self.assertEqual(self.device.targeted, [
            ("one", KEYBOARD, key_report("X")), ("one", KEYBOARD, IDLE),
            ("two", HOME, b"\x01"), ("two", HOME, b"\x00"),
            ("one", HOME, b"\x01"), ("one", HOME, b"\x00")])

    async def test_chrome_popout_preserves_live_session_and_releases_on_exit(self):
        self.fake_radio()
        self.popups = True
        self.script = """
        async function popTest() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          await wait(() => displayed && link === "ready");
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          const connection = socket, videoDecoder = decoder, original = grant;
          const open = window.open;
          window.open = () => null;
          byId("popOut").click();
          window.open = open;
          if (!element("popError").textContent || popouts.size || !host.isConnected || !grant) return;
          byId("popOut").click();
          const {win, parked} = popouts.get(1);
          await wait(() => win.document.hasFocus());
          await new Promise(r => setTimeout(r, 200));
          if (win.document !== host.ownerDocument || !parked.isConnected || host.hidden ||
              !byId("dock").offsetWidth || byId("popOut").offsetWidth || grant !== original) return;
          byId("savePhone").click();
          if (!editor.open || editor.ownerDocument !== win.document) return;
          field("deviceName").value = "Studio";
          field("confirmEdit").click();
          await wait(() => !editor.open && win.document.title.includes("Studio"));
          if (byId("popName").textContent !== "Studio" || byId("savePhone").offsetWidth) return;
          byId("home").click();
          await wait(() => !inFlight);
          byId("dock").click();
          await wait(() => document.hasFocus() && win.closed);
          if (popouts.size || element("pane1") !== host || socket !== connection ||
              decoder !== videoDecoder || !displayed || grant !== original) return;
          byId("popOut").click();
          const second = popouts.get(1).win;
          await wait(() => second.document.hasFocus());
          second.close();
          await wait(() => !popouts.size && document.hasFocus());
          if (host.ownerDocument !== document || element("pane1") !== host || grant !== original) return;
          screenView.dispatchEvent(new KeyboardEvent("keydown", {key:"P"}));
          await wait(() => !inFlight);
          byId("action").click();
        }
        popTest();
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 1)
        self.assertEqual(self.device.targeted, [
            ("one", HOME, b"\x01"), ("one", HOME, b"\x00"),
            ("one", KEYBOARD, key_report("P")), ("one", KEYBOARD, IDLE)])

    async def test_chrome_popouts_route_input_independently_and_rejoin_grid(self):
        self.fake_radio()
        self.popups = True
        async def two_phones(screen, ready):
            if screen.slot == 2:
                self.device.peers.add("two")
                self.device.home_peers.add("two")
            await self.simulate(screen, ready)
        self.watch.receive = two_phones
        self.script = """
        async function twoWindows() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 15));
          };
          await wait(() => displayed && link === "ready");
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          const original = grant;
          element("new").click();
          const second = element("pane2");
          const other = id => second.shadowRoot.getElementById(id);
          await wait(() => !other("again").disabled);
          other("again").click();
          await wait(() => !other("video").hidden && other("action").textContent === "Enable Control");
          if (!other("popOut").offsetWidth || !byId("popOut").offsetWidth) return;
          other("popOut").click();
          const popup = popouts.get(2).win;
          await wait(() => popup.document.hasFocus());
          if (layout !== 1 || host.hidden || second.hidden || !other("action").offsetWidth) return;
          other("action").click();
          if (!other("control").open || !other("target").textContent.includes("In use on iPhone 1")) return;
          other("enable").click();
          await wait(() => !other("home").hidden);
          other("home").click();
          await new Promise(r => setTimeout(r, 200));
          if (grant !== original || selected !== 1) return;
          byId("popOut").click();
          const first = popouts.get(1).win;
          await wait(() => first.document.hasFocus());
          if (first === popup || popouts.size !== 2 || host.ownerDocument !== first.document) return;
          const point = (type,y) => {
            const r = screenView.getBoundingClientRect();
            const scale = Math.min(r.width / 270, r.height / 540);
            screenView.dispatchEvent(new PointerEvent(type,{isPrimary:true,pointerId:1,
              clientX:r.left+r.width/2,clientY:r.top+r.height/2+(y-.5)*540*scale}));
          };
          screenView.setPointerCapture = () => {};
          point("pointerdown",.985);
          point("pointerup",.985);
          await wait(() => !inFlight);
          point("pointerdown",.985);
          point("pointermove",.7);
          point("pointerup",.7);
          await wait(() => !inFlight && !queue.length);
          screenView.dispatchEvent(new KeyboardEvent("keydown",{key:"A"}));
          await wait(() => !inFlight);
          byId("dock").click();
          await wait(() => first.closed && layout === "grid");
          if (element("pane1") !== host || second.hidden || !element("pane2").classList.contains("parked")) return;
          element("pane2").querySelector(".text").click();
          await wait(() => popup.closed && document.hasFocus());
          if (element("pane2") !== second || popouts.size || grant !== original ||
              other("home").hidden || !host.classList.contains("side")) return;
          other("video").focus();
          other("video").dispatchEvent(new KeyboardEvent("keydown",{key:"B"}));
          await new Promise(r => setTimeout(r, 150));
          window.dispatchEvent(new Event("blur"));
        }
        twoWindows();
        """
        self.expected_releases = 2
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        sent = self.device.targeted
        self.assertEqual([(peer, report) for peer, kind, report in sent if kind == HOME],
                         [("two", b"\x01"), ("two", b"\x00"), ("one", b"\x01"), ("one", b"\x00")])
        touch = [(peer, report) for peer, kind, report in sent if kind == TOUCH]
        self.assertEqual({peer for peer, _ in touch}, {"one"})
        self.assertEqual(touch[-1][1], EMPTY)
        self.assertAlmostEqual(struct.unpack_from("<HH", touch[0][1], 2)[1], 9981, delta=30)
        self.assertEqual([(peer, report) for peer, kind, report in sent if kind == KEYBOARD],
                         [("one", key_report("A")), ("one", IDLE), ("two", key_report("B")), ("two", IDLE)])

    async def test_chrome_reconnect_after_unexpected_airplay_disconnect(self):
        self.fake_radio()
        async def disconnect_once(screen, ready):
            if self.rx_count == 0:
                self.rx_count += 1
                task = asyncio.create_task(ready(screen, "Test phone", "0000"))
                try:
                    await asyncio.sleep(.2)
                    screen.close("control_lost")
                    await asyncio.sleep(.1)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            else:
                await self.simulate(screen, ready)

        self.watch.receive = disconnect_once
        self.script = """
        async function retry() {
          const wait = async test => {
            while (!test()) await new Promise(r => setTimeout(r, 20));
          };
          await wait(() => phase === "error");
          if (byId("heading").textContent !== "AirPlay disconnected") return;
          if (byId("name").textContent || pairingCode || !byId("steps").hidden) return;
          byId("again").click();
          await wait(() => displayed && link === "ready");
          if (grant) return;
          byId("action").click();
          byId("enable").click();
          await wait(() => grant);
          byId("action").click();
        }
        retry();
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.rx_count, 2)
        self.assertFalse(self.device.sent)

    async def test_chrome_changing_frames_and_diagnostics(self):
        self.direct = self.watch.stats = True
        # Only inspect generated grayscale frames in the isolated test browser.
        self.script = """
        const originalDraw = ctx.drawImage.bind(ctx);
        let dark = false, bright = false;
        ctx.drawImage = (...args) => {
          originalDraw(...args);
          const level = ctx.getImageData(2,2,1,1).data[0];
          dark ||= level < 60;
          bright ||= level > 180;
        };
        const originalSend = send;
        send = event => {
          if (event.type !== "stats" || (dark && bright)) originalSend(event);
        };
        """
        await self.test_chrome_first_frame()
        self.assertEqual(self.stats["decoded"], 37)
        self.assertEqual(self.stats["audio_packets"], 0)
        self.assertGreater(self.stats["drawn"], 5)
        self.assertEqual((self.stats["receiver_errors"], self.stats["browser_errors"]), (0,0))

    async def test_chrome_first_frame(self):
        # Acknowledgement is sent only after Chrome decodes and draws a frame.
        try:
            chrome = chrome_path()
        except FileNotFoundError:
            self.skipTest("Chrome is required for the browser tests")

        remaining = getattr(self, "expected_releases", 1)
        def detect(event):
            nonlocal remaining
            if self.watch.stats and event.startswith("Preview frames "):
                self.stats = {key: int(value) for key, value in
                              (item.split("=") for item in event.split()[2:])}
                self.seen.set()
            elif event == ("Input released." if self.script else "Chrome displayed the first frame."):
                remaining -= 1
                if not remaining:
                    self.seen.set()

        with tempfile.TemporaryDirectory(prefix="watch-test-",ignore_cleanup_errors=True) as profile:
            with patch("watch.notice",detect):
                browser = subprocess.Popen(
                    [chrome,"--headless=new","--no-first-run","--disable-background-networking",
                     *(["--disable-popup-blocking"] if getattr(self, "popups", False) else []),
                     "--disable-sync","--no-default-browser-check","--user-data-dir="+profile,"--app="+self.url],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    # Give a cold Chrome process its own startup budget. Once
                    # it requests the viewer, keep both receiver deadlines.
                    await asyncio.wait_for(self.script_requested.wait(), 30)
                    await asyncio.wait_for(self.sent.wait(),10)
                    await asyncio.wait_for(self.seen.wait(),10)
                    self.stop_stream.set()
                finally:
                    if browser.poll() is None:
                        browser.terminate()
                    await asyncio.to_thread(browser.wait,timeout=6)


if __name__ == "__main__":
    unittest.main()
