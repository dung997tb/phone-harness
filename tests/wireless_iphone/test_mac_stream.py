"""AirPlay control replies and discovery lifecycle. Traffic stays on loopback."""
import asyncio
import plistlib
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from pylibairplay.features import Feature
from pylibairplay.rtsp.server import Request, Response
from mac.stream import PreviewReceiver


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.receiver = PreviewReceiver(name="Preview Test", bind="127.0.0.1", port=0,
                                        state_path=str(Path(folder.name) / "test.json"))
        self.addAsyncCleanup(self.receiver.close)

    async def reply(self, streams, method="SETUP"):
        request = Request(method, "/", "RTSP/1.0", {"cseq": "4"}, b"")
        response = Response(body=plistlib.dumps({"streams": streams}, fmt=plistlib.FMT_BINARY))
        writer = MagicMock()
        writer.get_extra_info.return_value = ("127.0.0.1", 12345)
        writer.drain = AsyncMock()
        await self.receiver._write(writer, response, request, None)
        head, body = writer.write.call_args.args[0].split(b"\r\n\r\n", 1)
        self.assertIn(f"Content-Length: {len(body)}".encode(), head)
        self.assertIn(b"CSeq: 4", head)
        return plistlib.loads(body)["streams"]

    async def test_muted_receiver_advertises_its_silent_audio_track(self):
        # Muting accepts and discards the stream. Removing AUDIO would request phone playback.
        info = self.receiver.info_plist()
        self.assertTrue(info["features"] & Feature.AUDIO)
        with patch("mac.stream.Announcement") as advert:
            advert.return_value.start = AsyncMock()
            advert.return_value.stop = AsyncMock()
            await self.receiver._publish()
            self.assertEqual(advert.call_args.args[0].features, info["features"])
            await self.receiver.close()

    async def test_real_udp_ports_for_audio_and_repeated_setups(self):
        original = [{"type": 110, "dataPort": 1234}, {"type": 96, "dataPort": 0}]
        result = await self.reply(original)
        self.assertEqual(result[0], original[0])
        ports = result[1]
        self.assertGreater(ports["dataPort"], 0)
        self.assertGreater(ports["controlPort"], 0)
        self.assertNotEqual(ports["dataPort"], ports["controlPort"])
        self.assertEqual(result, await self.reply(original))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for key in ("controlPort", "dataPort"):
                sock.sendto(b"synthetic", ("127.0.0.1", ports[key]))
        async with asyncio.timeout(1):
            while not self.receiver.audio.packets:
                await asyncio.sleep(.01)
        self.assertEqual(self.receiver.audio.packets, 1)
        self.receiver.audio.datagram_received(b"ignored", ("192.0.2.20", 1))
        self.assertEqual(self.receiver.audio.packets, 1)
        transports = self.receiver.audio_ports
        await self.receiver.close()
        self.assertTrue(all(t.is_closing() for t in transports))
        self.assertIsNone(self.receiver.audio_ports)

    async def test_unrelated_responses_unchanged(self):
        streams = [{"type": 110, "dataPort": 8000}, {"type": 96, "dataPort": 9090}]
        self.assertEqual(await self.reply(streams), streams)
        self.assertEqual(await self.reply([], "RECORD"), [])
        self.assertIsNone(self.receiver.audio_ports)

    async def test_audio_setup_through_library_control_listener(self):
        # Exercise the pinned library's actual SETUP dispatch and reply format.
        with patch("mac.stream.Announcement") as advert:
            advert.return_value.start = AsyncMock()
            advert.return_value.stop = AsyncMock()
            task = asyncio.create_task(self.receiver.serve())
            try:
                async with asyncio.timeout(2):
                    while not self.receiver.port:
                        if task.done():
                            await task
                        await asyncio.sleep(.01)
                    reader, writer = await asyncio.open_connection(self.receiver.bind, self.receiver.port)
                    try:
                        body = plistlib.dumps({"streams": [{"type": 96}]}, fmt=plistlib.FMT_BINARY)
                        writer.write(b"SETUP rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\n"
                                     b"Content-Type: application/x-apple-binary-plist\r\n"
                                     + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
                        await writer.drain()
                        headers = await reader.readuntil(b"\r\n\r\n")
                        self.assertIn(b"RTSP/1.0 200 OK", headers)
                        length = int(headers.split(b"Content-Length: ")[1].splitlines()[0])
                        stream, = plistlib.loads(await reader.readexactly(length))["streams"]
                        for transport, key in zip(self.receiver.audio_ports, ("dataPort", "controlPort")):
                            self.assertEqual(stream[key], transport.get_extra_info("sockname")[1])
                    finally:
                        writer.close()
                        await writer.wait_closed()
            finally:
                await self.receiver.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_listener_published_with_actual_port_and_withdrawn_only_once(self):
        events = []
        async def register(record, ttl):
            self.assertGreater(record.port, 0)
            self.assertEqual(record.port, self.receiver.port)
            self.assertEqual(ttl, 30)
            async def sent():
                events.append("published")
            return sent()
        async def unregister(record):
            async def sent():
                await asyncio.sleep(.01)
                events.append("withdrawn")
            return sent()
        async def shutdown():
            events.append("closed")
        with patch("mac.stream.AsyncZeroconf") as factory:
            zc = factory.return_value
            zc.async_register_service = register
            zc.async_unregister_service = unregister
            zc.async_close = shutdown
            task = asyncio.create_task(self.receiver.serve())
            try:
                async with asyncio.timeout(2):
                    while not events:
                        if task.done():
                            await task
                        await asyncio.sleep(.01)
                self.assertEqual(events, ["published"])
                self.receiver.on_session(MagicMock(device_name="Studio iPhone"))
                self.assertEqual(self.receiver.video_name, "Studio iPhone")
                self.assertIsNone(self.receiver.end_reason)
                self.receiver.on_session(None)
                self.assertEqual(self.receiver.end_reason, "AirPlay session changed")
                await asyncio.gather(self.receiver.close(), self.receiver.close())
                self.assertEqual(events, ["published", "withdrawn", "closed"])
                self.assertFalse(self.receiver._server.is_serving())
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_video_end_time_records_first_callback_only(self):
        from datetime import datetime, timezone
        with patch("mac.stream.Announcement") as advert:
            advert.return_value.start = AsyncMock()
            advert.return_value.stop = AsyncMock()
            task = asyncio.create_task(self.receiver.serve())
            try:
                async with asyncio.timeout(2):
                    while not self.receiver.port:
                        if task.done():
                            await task
                        await asyncio.sleep(.01)
                self.assertIsNone(self.receiver.ended_at)
                before = datetime.now(timezone.utc)
                self.receiver.on_end(None)
                self.assertEqual(self.receiver.end_reason, "AirPlay video connection closed")
                first = self.receiver.ended_at
                self.assertLessEqual(before, first)
                self.assertLessEqual(first, datetime.now(timezone.utc))
                self.receiver.on_end(None)
                self.assertIs(self.receiver.ended_at, first)
            finally:
                await self.receiver.close()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
