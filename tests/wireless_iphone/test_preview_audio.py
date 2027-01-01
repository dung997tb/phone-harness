"""Loopback-only checks. No phone, discovery, media recording or Bluetooth."""
import asyncio
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from pylibairplay import Receiver
from pylibairplay.features import Feature
from pylibairplay.session import Response

from windows_preview_audio import PreviewReceiver
from watch import PreviewScreen, receive_preview


def response(*streams):
    return Response(body=plistlib.dumps({"streams": list(streams)}, fmt=plistlib.FMT_BINARY))


class AudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.options = dict(bind="127.0.0.1", port=0, state_path=str(Path(tmp.name) / "state.json"))
        self.events = []
        self.screen = PreviewScreen()
        self.rx = PreviewReceiver(notice=self.events.append, count_packet=self.screen.count_audio,
                                  **self.options)
        self.addAsyncCleanup(self.rx.close)

    async def setup_request(self, receiver):
        # Pass a synthetic request through the pinned protocol handler, including
        # serialization and Content-Length. Never publish a real receiver.
        server = await asyncio.start_server(receiver._handle_control, "127.0.0.1", 0)
        async with server, asyncio.timeout(4):
            reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
            try:
                body = plistlib.dumps({"streams": [{"type": 96}]}, fmt=plistlib.FMT_BINARY)
                writer.write(b"SETUP rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\n"
                             b"Content-Type: application/x-apple-binary-plist\r\n"
                             + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
                await writer.drain()
                headers = await reader.readuntil(b"\r\n\r\n")
                self.assertIn(b"RTSP/1.0 200 OK", headers)
                size = int(headers.lower().split(b"content-length: ")[1].splitlines()[0])
                stream, = plistlib.loads(await reader.readexactly(size))["streams"]
                return stream
            finally:
                writer.close()
                await writer.wait_closed()

    async def test_original_and_preview_on_same_setup(self):
        original = Receiver(**self.options)
        self.addAsyncCleanup(original.close)
        baseline = await self.setup_request(original)
        self.assertEqual(baseline, {"type": 96, "dataPort": 0})
        live = await self.setup_request(self.rx)
        self.assertEqual(live["type"], 96)
        self.assertNotEqual(live["dataPort"], live["controlPort"])
        for key, transport in zip(("dataPort", "controlPort"), self.rx._audio_ports):
            self.assertGreater(live[key], 0)
            self.assertEqual(transport.get_extra_info("sockname"), ("127.0.0.1", live[key]))
        # Only the first matching data packet should generate a status event.
        sender, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))
        try:
            for key in ("controlPort", "dataPort", "dataPort"):
                sender.sendto(b"synthetic", ("127.0.0.1", live[key]))
            async with asyncio.timeout(2):
                while self.screen.audio_packets < 2:
                    await asyncio.sleep(.01)
        finally:
            sender.close()
        self.assertEqual(self.events, ["AirPlay audio ports ready.", "AirPlay audio data received."])
        self.assertEqual(self.screen.audio_packets, 2)
        self.assertEqual(PreviewScreen().audio_packets, 0)

    async def test_reuse_cleanup_and_peer_isolation(self):
        replies = [response({"type": 96, "dataPort": 0}) for _ in range(4)]
        await asyncio.gather(*(self.rx._audio_setup(r, "127.0.0.1") for r in replies[:2]))
        self.assertEqual(replies[0].body, replies[1].body)
        self.assertEqual(self.events, ["AirPlay audio ports ready."])
        ports = self.rx._audio_ports
        original = replies[2].body
        await self.rx._audio_setup(replies[2], "192.0.2.1")
        self.assertEqual(replies[2].body, original)
        ports[0].get_protocol().datagram_received(b"unrelated", ("192.0.2.1", 12))
        self.assertFalse(ports[0].get_protocol().received)
        self.assertEqual(self.screen.audio_packets, 0)
        await self.rx.close()
        self.assertTrue(all(t.is_closing() for t in ports))
        await self.rx._audio_setup(replies[3], "127.0.0.1")
        self.assertEqual(replies[3].body, original)
        self.assertIsNone(self.rx._audio_ports)

    async def test_never_change_other_streams(self):
        other = [{"type": 110, "dataPort": 9234}, {"type": 103, "dataPort": 0},
                 {"type": 96, "dataPort": 8765, "controlPort": 8766}]
        untouched = response(*other)
        previous = untouched.body
        await self.rx._audio_setup(untouched, "127.0.0.1")
        self.assertEqual(untouched.body, previous)
        self.assertIsNone(self.rx._audio_ports)
        mixed = response(*other, {"type": 96, "dataPort": 0})
        await self.rx._audio_setup(mixed, "127.0.0.1")
        streams = plistlib.loads(mixed.body)["streams"]
        self.assertEqual(streams[:-1], other)
        self.assertGreater(streams[-1]["controlPort"], 0)

    async def test_second_bind_failure_preserves_video_only_response(self):
        data = Mock()
        create = AsyncMock(side_effect=[(data, None), OSError("bind failed")])
        reply = response({"type": 96, "dataPort": 0})
        original = reply.body
        with patch.object(asyncio.get_running_loop(), "create_datagram_endpoint", create):
            await self.rx._audio_setup(reply, "127.0.0.1")
        data.close.assert_called_once()
        self.assertIsNone(self.rx._audio_ports)
        self.assertEqual(reply.body, original)
        self.assertEqual(self.events, ["AirPlay audio ports unavailable."])

    async def test_only_preview_opts_in(self):
        with patch("watch.airplay.serve", new_callable=AsyncMock) as serve:
            await receive_preview(self.screen, None)
        self.assertIs(serve.await_args.kwargs["receiver_factory"].func, PreviewReceiver)
        self.assertIsNone(serve.await_args.kwargs["session_timeout"])
        self.assertNotIn("phone_audio", serve.await_args.kwargs["receiver_factory"].keywords)
        serve.await_args.kwargs["receiver_factory"].keywords["count_packet"]()
        self.assertEqual(self.screen.audio_packets, 1)

    async def test_two_receivers_publish_distinct_identities_and_stop_independently(self):
        screens = [PreviewScreen(1), PreviewScreen(2)]
        ready = {}
        async def capture(screen, name, pin):
            ready[screen.slot] = name
            await screen.ended.wait()
        with patch("watch.airplay.route", return_value="127.0.0.1"), \
                patch("windows_preview_audio.Advertiser", autospec=True) as publish:
            tasks = [asyncio.create_task(receive_preview(screen, capture)) for screen in screens]
            try:
                async with asyncio.timeout(6):
                    while len(ready) < 2:
                        for task in tasks:
                            if task.done():
                                await task
                                self.fail("Receiver exited before publication")
                        await asyncio.sleep(.02)
                    one, two = [call.args[0] for call in publish.call_args_list]
                    self.assertEqual(set(ready.values()), {one.name, two.name})
                    self.assertNotEqual(one.name, two.name)
                    self.assertNotEqual(one.device_id, two.device_id)
                    self.assertTrue(one.port and two.port and one.port != two.port)
                    self.assertTrue(one.features & two.features & Feature.AUDIO)
                    screens[0].close()
                    await tasks[0]
                    self.assertFalse(tasks[1].done())
                    self.assertFalse(screens[1].ended.is_set())
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def test_discovery_probe_cannot_stop_a_session(self):
        published = self.rx.published = asyncio.Event()
        end = self.rx.on_end = Mock()
        with patch("windows_preview_audio.Advertiser", autospec=True):
            task = asyncio.create_task(self.rx.serve())
            try:
                async with asyncio.timeout(5):
                    await published.wait()
                    reader, writer = await asyncio.open_connection("127.0.0.1", self.rx.port)
                    try:
                        writer.write(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
                        await writer.drain()
                        self.assertIn(b"200 OK", await reader.readuntil(b"\r\n\r\n"))
                    finally:
                        writer.close()
                        await writer.wait_closed()
                    while self.rx._controls:
                        await asyncio.sleep(.01)
                    end.assert_not_called()
                    self.assertTrue(self.rx._server.is_serving())
                    await self.setup_request(self.rx)
                    while self.rx._controls:
                        await asyncio.sleep(.01)
                    end.assert_called_once_with("control_lost")
            finally:
                await self.rx.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_audio_matches_discovery_and_stop_disconnects_clients(self):
        rx = self.rx
        with patch("windows_preview_audio.Advertiser", autospec=True) as advertiser:
            task = asyncio.create_task(rx.serve())
            try:
                async with asyncio.timeout(4):
                    while not advertiser.called:
                        if task.done():
                            await task
                        await asyncio.sleep(.01)
                    info = advertiser.call_args.args[0]
                    self.assertEqual(info.features, rx.info_plist()["features"])
                    self.assertTrue(info.features & Feature.AUDIO)
                    reader, writer = await asyncio.open_connection("127.0.0.1", rx._event_port)
                    try:
                        while not rx._writers:
                            await asyncio.sleep(.01)
                        await rx.close()
                        self.assertEqual(await reader.read(), b"")
                        self.assertFalse(rx._server.is_serving())
                        advertiser.return_value.stop.assert_awaited_once()
                    finally:
                        writer.close()
                        await writer.wait_closed()
            finally:
                await rx.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_discovery_timeouts_never_leave_a_listener_or_report_ready(self):
        self.rx.published = asyncio.Event()
        blocked = asyncio.Event()
        with patch("windows_preview_audio.Advertiser", autospec=True) as advertiser, \
                patch("windows_preview_audio.PUBLISH_TIMEOUT", .5), \
                patch("windows_preview_audio.WITHDRAW_TIMEOUT", .05):
            advertiser.return_value.start.side_effect = blocked.wait
            advertiser.return_value.stop.side_effect = blocked.wait
            async with asyncio.timeout(3):
                with self.assertRaises(TimeoutError):
                    await self.rx.serve()
                self.assertFalse(self.rx.published.is_set())
                await self.rx.close()
                self.assertFalse(self.rx._server.is_serving())
                self.assertFalse(self.rx._event_server.is_serving())
                self.assertTrue(self.rx._timing_transport.is_closing())
                self.assertIn("AirPlay discovery cleanup interrupted.", self.events)
