"""Offline receiver tests. No phone, microphone, network listener or recording."""
import asyncio
import unittest
from fractions import Fraction
from unittest.mock import patch

import av
from PIL import Image, ImageDraw, ImageFont
from pylibairplay import Codec, VideoAccessUnit

from airplay import Screen, serve


class ReceiverLifetime(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_waits_for_disconnect_while_cli_keeps_its_limit(self):
        class Receiver:
            def __init__(self, **options):
                self.port = options["port"]

            async def serve(self):
                await asyncio.Event().wait()

            async def close(self):
                self.closed = True

        async def end(screen, name, pin):
            screen.close()

        wait = asyncio.wait

        async def skip_startup(tasks, **options):
            if options.get("timeout") == 2:
                return set(), set(tasks)
            return await wait(tasks, **options)

        for kwargs, expected in (({}, 600), ({"session_timeout": None}, None)):
            screen = Screen()
            receiver = Receiver(port=0)
            with (self.subTest(timeout=expected), patch("airplay.route", return_value="127.0.0.1"),
                  patch("airplay.asyncio.wait", side_effect=skip_startup) as observed,
                  patch("builtins.print")):
                await serve(screen, end, receiver_factory=lambda **opts: receiver, **kwargs)
                self.assertEqual(observed.await_args_list[1].kwargs["timeout"], expected)
                self.assertTrue(receiver.closed)
                self.assertTrue(screen.ended.is_set())


def encode(images):
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height = images[0].size
    codec.time_base = Fraction(1, 30)
    codec.pix_fmt = "yuv420p"
    codec.options = {"tune": "zerolatency"}
    for image in images + [None]:
        frame = av.VideoFrame.from_image(image) if image else None
        for packet in codec.encode(frame):
            yield VideoAccessUnit(bytes(packet), Codec.H264, 0, packet.is_keyframe,
                                  codec.width, codec.height)


class TestScreen(unittest.IsolatedAsyncioTestCase):
    def test_latest_frame_only(self):
        screen = Screen()
        frames = [Image.new("RGB", (240, 360), shade) for shade in ("white", "black")]
        for unit in encode(frames):
            screen.video(unit)
        self.assertEqual(screen.count, 2)
        self.assertLess(max(screen.frame.to_image().getpixel((120, 180))), 10)

    async def test_drops_late_packets(self):
        screen = Screen()
        unit = next(encode([Image.new("RGB", (240, 360))]))
        screen.video(unit)
        screen.close()
        screen.video(unit)
        self.assertIsNone(screen.frame)
        self.assertIsNone(screen.decoder)
        with self.assertRaisesRegex(RuntimeError, "Disconnected"):
            await screen.text()

    async def test_no_screen_before_video(self):
        with self.assertRaisesRegex(RuntimeError, "Waiting"):
            await Screen().text()

    async def test_disconnect_during_ocr(self):
        screen = Screen()
        screen.video(next(encode([Image.new("RGB", (240, 360))])))

        async def delayed(image):
            screen.close()
            return [{"text": "stale"}]

        with patch("airplay.recognize", delayed):
            with self.assertRaisesRegex(RuntimeError, "Disconnected"):
                await screen.text()

    @unittest.skipUnless(__import__("sys").platform == "win32", "Windows OCR")
    async def test_video_to_text(self):
        image = Image.new("RGB", (480, 840), "white")
        font = ImageFont.truetype("arial.ttf", 48)
        ImageDraw.Draw(image).text((48, 72), "Phone Harness", font=font, fill="black")
        screen = Screen()
        screen.video(next(encode([image])))
        rows = await screen.text()
        self.assertEqual(rows[0]["text"], "Phone Harness")
        self.assertLess(abs(rows[0]["x"] - 200), 15)
        self.assertLess(abs(rows[0]["y"] - 104), 15)
