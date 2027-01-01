"""Offline checks for the Windows HID transport."""
import time
import unittest

import av
from PIL import Image

from airplay import Screen
from gestures import Pointer
from reports import (IDLE, KEYBOARD, MAP, POINTER, US_KEYS, connected,
                     key_report, keys, pointer_packet, strokes)


class FakeDevice:
    active_id = None

    def __init__(self):
        self.events = []
        self.peers = {KEYBOARD: {"phone": None}, POINTER: {"phone": None}}

    def clients(self):
        return self.peers

    async def send(self, kind, report):
        self.events.append((kind, report))


class ReportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = FakeDevice()
        connected(self.device)
        self.screen = Screen()
        self.screen.frame = av.VideoFrame.from_image(Image.new("RGB", (100, 200)))
        self.screen.updated = time.monotonic()
        self.events = self.device.events

    def test_hid(self):
        self.assertEqual(len(US_KEYS), 95)
        self.assertEqual(key_report("A")[:3], bytes((2,0,4)))
        self.assertEqual(key_report("Enter")[2], 40)
        self.assertEqual(key_report(" ", 8)[:3], bytes((8,0,44)))
        self.assertEqual(pointer_packet(1,-20,30,-1), bytes((1,236,30,255)))
        for args in [(8,0,0,0), (1,-130,0,0), (0,2.0,0,0), (True,0,0,0)]:
            with self.assertRaises(ValueError):
                pointer_packet(*args)

    async def test_pointer_gestures(self):
        mouse = Pointer(self.device, self.screen)
        with self.assertRaises(RuntimeError):
            await mouse.relative(0, -10, 12, drag=True)
        self.assertFalse(self.events)
        await mouse.scroll(dy=-450)
        self.assertEqual([e[1][3] for e in self.events], [250,250,255,0])
        self.assertTrue(all(not any(e[1][:3]) for e in self.events))
        mouse.last_hover = time.monotonic()
        await mouse.relative(0,-10,12,drag=True)
        self.assertEqual(self.events[-1], (POINTER,bytes(4)))
        self.assertEqual(mouse.last_hover,0)

    def test_key_reports(self):
        self.assertEqual(list(strokes("H")), [bytes([2,0,11,0,0,0,0,0]), IDLE])
        for text in ("hello", "One two 123!"):
            frames = list(strokes(text))
            self.assertEqual(len(frames), 2 * len(text))
            self.assertEqual(frames[1::2], [IDLE] * len(text))
            self.assertTrue(all(len(frame) == 8 for frame in frames))
            self.assertNotIn(40, [frame[2] for frame in frames])  # Return

    def test_descriptor(self):
        # Decode global Report ID, Size and Count, then sum the bits per report.
        sizes = {}
        pos = 0
        while pos < len(MAP):
            tag = MAP[pos]
            n = (0,1,2,4)[tag & 3]
            value = int.from_bytes(MAP[pos+1:pos+1+n], "little")
            pos += n+1
            if tag == 0x85:
                report = value
            if tag == 0x75:
                width = value
            if tag == 0x95:
                count = value
            if tag in (0x81,0x91):
                key = (report, tag)
                sizes[key] = sizes.get(key, 0) + width * count
        self.assertEqual(sizes, {(KEYBOARD,0x81):64, (KEYBOARD,0x91):8, (POINTER,0x81):32})

    def test_different_devices(self):
        self.assertTrue(connected(self.device))
        self.device.peers[POINTER] = {"extra": None}
        with self.assertRaisesRegex(RuntimeError, "More than one"):
            connected(self.device)
        self.device.peers = {KEYBOARD: {"other": None}, POINTER: {}}
        with self.assertRaisesRegex(RuntimeError, "changed"):
            connected(self.device)

    def test_shortcut_has_key_up(self):
        for combo, usage in (("cmd+space", 0x2c), ("cmd+t", 0x17), ("cmd+l", 0x0f)):
            reports = keys(combo)
            self.assertEqual([(r[0], r[2]) for r in reports],
                             [(8, 0), (8, usage), (8, 0), (0, 0)])
            self.assertEqual(reports[-1], IDLE)
