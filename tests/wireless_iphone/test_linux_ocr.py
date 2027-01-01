"""Run the Linux OCR engine on generated H.264 frames."""
from importlib.util import find_spec
import sys
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

import airplay
import navigation
from airplay import Screen
from linux_ocr import session_ocr
from .test_airplay import encode


def frame():
    image = Image.new("RGB", (480, 840), "white")
    ImageDraw.Draw(image).text((34, 64), "Phone Harness", fill="black",
                               font=ImageFont.load_default(size=42))
    return next(encode([image]))


class Recognition(unittest.IsolatedAsyncioTestCase):
    async def test_ocr_is_scoped_to_the_linux_cli_session(self):
        original = airplay.recognize, navigation.recognize
        screen = Screen()
        screen.video(frame())
        rows = [{"text": "Search"}]
        with patch("linux_ocr.read", return_value=rows) as read:
            with self.assertRaisesRegex(RuntimeError, "session ended"):
                with session_ocr():
                    self.assertEqual(await screen.text(), rows)
                    self.assertEqual(await navigation.recognize(screen.frame.to_image()), rows)
                    raise RuntimeError("session ended")
            self.assertEqual(read.call_count, 2)
        self.assertEqual((airplay.recognize, navigation.recognize), original)

    @unittest.skipUnless(sys.platform == "linux" and find_spec("tesserocr"), "requires Linux Tesseract")
    async def test_real_decoded_pixels_and_empty_screen(self):
        self.enterContext(session_ocr())
        screen = Screen()
        screen.video(frame())
        row, = await screen.text()
        self.assertEqual(row["text"], "Phone Harness")
        self.assertEqual(row["source"], "pixels")
        self.assertAlmostEqual(row["x"], 178, delta=10)
        self.assertAlmostEqual(row["y"], 90, delta=10)
        self.assertGreater(row["confidence"], .7)
        self.assertLessEqual(row["confidence"], 1)
        screen = Screen()
        screen.video(next(encode([Image.new("RGB", (480, 840), "black")])))
        self.assertEqual(await screen.text(), [])
