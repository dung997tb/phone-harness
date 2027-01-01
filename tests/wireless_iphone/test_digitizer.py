"""Offline touchscreen checks. No Bluetooth or network required."""
import asyncio
import struct
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from airplay import Screen
from digitizer import TOUCH, TOUCH_MAP, EMPTY, Touch, coordinates
from phone_ops import Phone
from reports import MAP
from .test_reports import FakeDevice


class Digitizer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.device.touch = True
        self.device.peers[TOUCH] = {"phone": None}
        self.screen = Screen()
        self.screen.frame = SimpleNamespace(width=498, height=1080)
        self.screen.updated = time.monotonic()
        self.finger = Touch(self.device, self.screen)
        self.events = self.device.events

    def test_descriptor_and_coordinates(self):
        self.assertLessEqual(len(MAP + TOUCH_MAP), 512)
        self.assertEqual(TOUCH_MAP.count(bytes.fromhex("09 22 a1 02")), 2)
        self.assertEqual(len(EMPTY), 13)
        self.assertEqual(coordinates(249, 540, 498, 1080), (5000, 5000))
        self.assertEqual(coordinates(0, 0, 498, 1080), (0, 0))
        for args in [(498, 1, 498, 1080), (1, -1, 498, 1080), (1, 1, 1080, 498),
                     (True, 1, 498, 1080), (float("nan"), 1, 498, 1080)]:
            with self.assertRaises(ValueError):
                coordinates(*args)

    async def test_move_and_lift_at_last_point(self):
        await self.finger.contact("down", 249, 540, 498, 1080)
        await self.finger.contact("move", 124.5, 270, 498, 1080)
        await self.finger.contact("up", 124.5, 270, 498, 1080)
        await self.finger.release()
        self.assertEqual(self.events, [
            (TOUCH, bytes.fromhex("01 01 88 13 88 13 00 00 00 00 00 00 01")),
            (TOUCH, bytes.fromhex("01 01 c4 09 c4 09 00 00 00 00 00 00 01")),
            (TOUCH, bytes.fromhex("00 01 c4 09 c4 09 00 00 00 00 00 00 01")),
            (TOUCH, EMPTY),
        ])

    async def test_stale_video_wrong_size_or_peer_do_not_tap(self):
        for phase in ("move", "up", "invalid"):
            with self.assertRaises(ValueError):
                await self.finger.contact(phase, 22, 22, 498, 1080)
        with self.assertRaises(RuntimeError):
            await self.finger.contact("down", 22, 22, 400, 800)
        for peers in ({}, {"other": None}):
            self.device.peers[TOUCH] = peers
            with self.assertRaises(RuntimeError):
                await self.finger.click(250, 600)
        self.device.peers[TOUCH] = {"phone": None}
        self.screen.close()
        with self.assertRaises(RuntimeError):
            await self.finger.click(250, 600)
        self.assertEqual(self.events, [])

    async def test_rotation_releases_even_when_size_changes(self):
        await self.finger.contact("down", 249, 540, 498, 1080)
        self.screen.frame = SimpleNamespace(width=1080, height=498)
        with self.assertRaises(RuntimeError):
            await self.finger.contact("move", 200, 500, 498, 1080)
        self.assertEqual(self.events[-1], (TOUCH, EMPTY))
        self.assertIsNone(self.finger.point)

    async def test_cancelled_hold_lifts(self):
        hold = asyncio.create_task(self.finger.click(249, 540, 2))
        await asyncio.sleep(0)
        hold.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await hold
        self.assertEqual(len(self.events), 3)
        self.assertEqual(self.events[-1], (TOUCH, EMPTY))

    async def test_phone_operations_and_default_opt_out(self):
        self.device.touch = False
        self.assertIsNone(Phone(self.device, self.screen).touch)
        self.device.touch = True
        phone = Phone(self.device, self.screen)
        with patch("digitizer.asyncio.sleep", new=AsyncMock()):
            await phone.op("input.tap", x=249, y=540)
            await phone.op("input.drag", x1=249, y1=540, x2=249, y2=270, steps=4)
        self.assertEqual(len(self.events), 10)
        self.assertTrue(all(kind == TOUCH for kind, _ in self.events))
        self.assertEqual(struct.unpack_from("<HH", self.events[-2][1], 2), (5000, 2500))
        self.assertEqual(self.events[-1], (TOUCH, EMPTY))

    async def test_no_repeated_down_after_failed_delivery(self):
        async def fail_down(kind, report):
            self.events.append((kind, report))
            if report[0]:
                raise OSError("lost delivery status")
        self.device.send = fail_down
        with self.assertRaises(OSError):
            await self.finger.click(249, 540)
        self.assertEqual([data[0] for _, data in self.events], [1, 0, 0])
        self.assertEqual(self.events[-1], (TOUCH, EMPTY))

    async def test_scroll_up_near_edge_does_not_leave_screen(self):
        with patch("digitizer.asyncio.sleep", new=AsyncMock()):
            await self.finger.scroll(249, 100, dy=-400, steps=5)
        points = [struct.unpack_from("<HH", data, 2) for _, data in self.events if data[0]]
        self.assertEqual(len(points), 6)
        self.assertTrue(all(x == 5000 and 0 < y < 10000 for x, y in points))
        self.assertTrue(all(a[1] > b[1] for a, b in zip(points, points[1:])))
