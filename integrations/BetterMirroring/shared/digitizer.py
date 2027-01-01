"""Opt-in BLE touchscreen. Uses mirrored portrait pixels, never mouse deltas."""
import asyncio
import math
import struct

from reports import connected

TOUCH = 4
FEATURE = 3
MAX_CONTACTS = 2
# HID Digitizers / Touch Screen. Two parallel Finger slots. Each carries a
# one-bit tip, seven padding bits, a contact ID and two little-endian axes.
_FINGER = bytes.fromhex("""
    05 0d 09 22 a1 02
    09 42 15 00 25 01 75 01 95 01 81 02
    75 07 81 03
    09 51 25 7f 75 08 81 02
    05 01 09 30 09 31 26 10 27 75 10 95 02 81 02
    c0
""")
TOUCH_MAP = (bytes.fromhex("05 0d 09 04 a1 01 85") + bytes([TOUCH])
             + _FINGER * MAX_CONTACTS
             + bytes.fromhex("05 0d 09 54 15 00 25 02 75 08 95 01 81 02 09 55 b1 02 c0"))
# The Report Reference identifies the characteristic. Do not prefix the ID.
_PACKET = struct.Struct("<BBHH6xB")
EMPTY = bytes(_PACKET.size)


def finger(point, *, down=True):
    """A single contact at normalized digitizer coordinates."""
    return _PACKET.pack(int(down), 1, *point, 1)


def coordinates(x, y, width, height):
    if (type(width) is not int or type(height) is not int or not 1 < width < height
            or type(x) not in (int, float) or type(y) not in (int, float)
            or not 0 <= x < width or not 0 <= y < height):
        raise ValueError("Use a point inside the portrait mirror.")
    return round(10000 * x / width), round(10000 * y / height)


class Touch:
    """One live finger. Never repeat a down, including after delivery failure."""

    def __init__(self, device, screen):
        self.device, self.screen = device, screen
        self.point = self.size = None
        self.lock = asyncio.Lock()

    def subscribed(self):
        return bool(self.device.active_id and
                    self.device.active_id in self.device.clients().get(TOUCH, {}))

    def bounds(self):
        if not self.screen.usable() or not connected(self.device) or not self.subscribed():
            raise RuntimeError("Connect Bluetooth touch and Screen Mirroring.")
        frame = self.screen.frame
        return frame.width, frame.height

    async def contact(self, phase, x, y, width, height):
        async with self.lock:
            if phase not in ("down", "move", "up") or (phase == "down") != (self.point is None):
                raise ValueError("Unexpected touch sequence.")
            try:
                point = coordinates(x, y, width, height)
                if self.bounds() != (width, height) or (self.size and self.size != (width, height)):
                    raise RuntimeError("Mirror size changed during touch.")
                if self.point != point:
                    self.size = width, height
                    self.point = point
                    await self.device.send(TOUCH, finger(point))
            except BaseException:
                await self._lift()
                raise
            if phase == "up":
                await self._lift()

    async def release(self):
        async with self.lock:
            await self._lift()

    async def _lift(self):
        if self.point is None:
            return
        # Keep the contact at its last position until the tip is up, even
        # when screen mirroring stops or the browser loses focus.
        try:
            await self.device.send(TOUCH, finger(self.point, down=False))
        finally:
            self.point = self.size = None
            await self.device.send(TOUCH, EMPTY)

    async def click(self, x, y, duration=.06):
        duration = float(duration)
        if not math.isfinite(duration) or not 0 <= duration <= 5:
            raise ValueError("Use a press of at most five seconds.")
        await self.contact("down", x, y, *self.bounds())
        try:
            await asyncio.sleep(max(.035, duration))
        finally:
            await self.release()

    async def drag(self, x1, y1, x2, y2, duration=.35, steps=18):
        size = self.bounds()
        coordinates(x2, y2, *size)
        if (type(steps) is not int or not 1 <= steps <= 100 or
                type(duration) not in (float, int) or not 0 < duration <= 5):
            raise ValueError("Invalid drag timing.")
        await self.contact("down", x1, y1, *size)
        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(duration / steps)
                await self.contact("move", x1 + (x2-x1)*i/steps, y1 + (y2-y1)*i/steps, *size)
        finally:
            await self.release()

    async def scroll(self, x, y, dx=0, dy=0, steps=12):
        # Phone Harness already supplies signed finger travel in image pixels.
        width, height = self.bounds()
        coordinates(x, y, width, height)
        if not all(type(d) in (float, int) and math.isfinite(d) for d in (dx, dy)):
            raise ValueError("Invalid scroll distance.")
        if not dx and not dy:
            return

        def segment(center, delta, size):
            delta = min(.8 * size, max(-.8 * size, delta))
            margin = abs(delta) / 2 + .05 * size
            if delta:
                center = min(size - margin, max(margin, center))
            return center - delta / 2, center + delta / 2

        x1, x2 = segment(x, dx, width)
        y1, y2 = segment(y, dy, height)
        await self.drag(x1, y1, x2, y2, .26, steps)
