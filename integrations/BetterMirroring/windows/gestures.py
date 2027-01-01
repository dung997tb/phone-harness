"""Relative Bluetooth pointer. Never click an inferred coordinate without visual feedback."""
import asyncio
import math
import re
import time
from PIL import ImageChops, ImageFilter

from reports import POINTER, connected, pointer_packet


def _dot(mask):
    """Measure one compact change. A clock tick or a few artifacts can be elsewhere."""
    w, h = mask.size
    size = min(w, h)
    lo, hi = max(6, .028 * size), .085 * size
    count = mask.histogram()[255]
    if not .35 * lo**2 <= count <= 5 * hi**2:
        return None
    # Merge nearby horizontal runs into components. Ignore isolated speckles.
    boxes = []
    for row in re.finditer(b"\xff{2,}", mask.tobytes()):
        y, x = divmod(row.start(), w)
        end = x + row.end() - row.start()
        if end > w:
            return None
        matches = [box for box in boxes if box[3] + 2 >= y and
                   box[0] <= end + 2 and box[2] + 2 >= x]
        rect = [x, y, end, y + 1, end - x]
        for box in matches:
            boxes.remove(box)
            rect = [min(rect[0], box[0]), min(rect[1], box[1]),
                    max(rect[2], box[2]), y + 1, rect[4] + box[4]]
        boxes.append(rect)
        if len(boxes) > 96:
            return None
    hits = []
    for x, y, right, bottom, area in boxes:
        width, height = right - x, bottom - y
        # On a similar-coloured background only the outer ring changes.
        if (lo <= width <= hi and lo <= height <= hi and
                .78 < width / height < 1.28 and area > .21 * width * height):
            hits.append(((x + right) / 2, (y + bottom) / 2))
    return hits[0] if len(hits) == 1 else None


def _background(a, b, c):
    """Median of three probe frames removes the dot wherever it moved."""
    low, high = ImageChops.darker(a, b), ImageChops.lighter(a, b)
    return ImageChops.lighter(low, ImageChops.darker(high, c))


def _locate(background, current):
    if background.size != current.size:
        return None
    change = ImageChops.difference(background, current).filter(ImageFilter.BoxBlur(1))
    return _dot(change.point(lambda p: 255 if p >= 8 else 0))


def position(a, b, current):
    """Find the last dot in three separated probe frames."""
    if a.size != b.size or b.size != current.size:
        return None
    return _locate(_background(a, b, current), current)


class Pointer:
    def __init__(self, device, screen):
        self.device, self.screen = device, screen
        self.last_hover = 0
        self.on_move = None
        self.measured = None
        self.residuals = []

    async def send(self, dx=0, dy=0, buttons=0, wheel=0):
        if not self.screen.usable() or not connected(self.device) or self.device.active_id not in self.device.clients()[POINTER]:
            raise RuntimeError("Connect a mouse and enable AssistiveTouch.")
        await self.device.send(POINTER, pointer_packet(buttons, dx, dy, wheel))
        if self.on_move and (dx or dy):
            self.on_move(dx, dy)

    def gray(self):
        if not self.screen.usable():
            raise RuntimeError("Lost the mirrored screen.")
        return self.screen.frame.to_image().convert("L")

    async def move(self, dx, dy):
        previous = self.screen.count
        await self.send(dx, dy)
        await asyncio.sleep(.17)
        if self.screen.count <= previous:
            await asyncio.sleep(.18)
        if self.screen.count <= previous:
            raise RuntimeError("No pointer motion on the mirror. Check AssistiveTouch.")
        return self.gray()

    async def aim(self, x, y):
        self.measured = None
        self.residuals = []
        self.last_hover = 0
        initial = self.gray()
        w, h = initial.size
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError("Target outside the mirrored screen.")
        # Wake a hidden dot. Two different reference positions let us ignore
        # the old dot even when the final corrections are only one pixel.
        await self.send(5, 4)
        await asyncio.sleep(.2)
        a = self.gray()
        for first, second in (((24, -18), (-30, -12)), ((-22, 21), (27, 22))):
            b = await self.move(*first)
            current = await self.move(*second)
            if not a.size == b.size == current.size == initial.size:
                raise RuntimeError("Mirror size changed during pointer alignment.")
            background = _background(a, b, current)
            here = _locate(background, current)
            prior = _locate(background, b)
            # A probe can clip at an edge. In that case the first correction
            # must verify the direction of motion before a click is possible.
            if here and not prior and math.dist(here, (x, y)) > 2:
                break
            if (here and prior and math.dist(here, prior) > min(w,h)*.065
                    and (here[0]-prior[0])*second[0] + (here[1]-prior[1])*second[1] > 0):
                break
            a = current
        else:
            raise RuntimeError("Couldn't verify pointer motion. No click sent.")
        # A long report is much faster than several small ones. Bound the
        # length and use the measured probe as the starting speed.
        gain = min(8, max(1, math.dist(prior, here)/math.hypot(*second))) if prior else 3.5
        for _ in range(14):
            if not here:
                break
            dx, dy = x-here[0], y-here[1]
            distance = math.hypot(dx, dy)
            self.residuals.append(round(distance, 1))
            if distance <= 2:
                # Verify the settled position against the same references.
                await asyncio.sleep(.075)
                final = self.gray()
                observed = _locate(background, final)
                if not observed or math.dist(observed, (x, y)) > 2:
                    break
                # An app transition during acquisition invalidates the target.
                change = ImageChops.difference(initial, final).histogram()
                if sum(change[32:]) > .035 * w * h:
                    break
                self.measured = observed
                return gain
            scale = min(32/distance, .90/gain)
            mx, my = round(dx*scale), round(dy*scale)
            if not mx and not my:
                if abs(dx) >= abs(dy):
                    mx = 1 if dx > 0 else -1
                else:
                    my = 1 if dy > 0 else -1
            d = await self.move(mx, my)
            nxt = _locate(background, d)
            # Do not trust an unrelated change or a frame that arrived before
            # Bluetooth input took effect.
            if not nxt or math.dist(nxt, here) < .5:
                await asyncio.sleep(.12)
                d = self.gray()
                nxt = _locate(background, d)
            if not nxt or (nxt[0]-here[0])*mx + (nxt[1]-here[1])*my <= 0:
                break
            delta = math.dist(nxt, here)
            if delta > 12*math.hypot(mx, my) + 3:
                break
            gain = max(.5, min(10, delta/max(1,math.hypot(mx,my))))
            here = nxt
        raise RuntimeError("Couldn't locate the iPhone pointer reliably. No click sent.")

    async def click(self, x, y, duration=.09):
        await self.aim(x, y)
        try:
            await self.send(buttons=1)
            await asyncio.sleep(max(.06, min(2, duration)))
        finally:
            await self.device.send(POINTER, bytes(4))

    async def drag(self, x1, y1, x2, y2, duration=.4, steps=14):
        w, h = self.gray().size
        if not 0 <= x2 < w or not 0 <= y2 < h:
            raise ValueError("Drag destination outside the mirrored screen.")
        gain = await self.aim(x1, y1)
        steps = min(40, max(3, int(steps)))
        dx, dy = (x2-x1)/gain/steps, (y2-y1)/gain/steps
        await self._stroke(round(dx), round(dy), steps, duration)

    async def relative(self, dx, dy, steps=1, drag=False):
        """Mouse reports for moving backgrounds. Inspect the cursor after a hover."""
        if (not all(type(n) is int for n in (dx, dy, steps)) or not 1 <= steps <= 24
                or max(abs(dx), abs(dy)) > 100 or not (dx or dy)):
            raise ValueError("Use a nonzero relative motion and 1 to 24 steps.")
        if drag:
            if (not self.last_hover or time.monotonic() - self.last_hover > 20
                    or steps < 4 or max(abs(dx), abs(dy)) * steps < 40):
                raise RuntimeError("Move the pointer and verify its position before a drag.")
            self.last_hover = 0
            await self._stroke(dx, dy, steps, .24)
        else:
            self.last_hover = 0
            before = self.screen.count
            for _ in range(steps):
                await self.send(dx, dy)
                await asyncio.sleep(.024)
            await asyncio.sleep(.16)
            if before == self.screen.count:
                raise RuntimeError("No new frame after moving the pointer.")
            self.last_hover = time.monotonic()

    async def _stroke(self, dx, dy, steps, duration):
        pointer_packet(1, dx, dy, 0)
        try:
            await self.send(buttons=1)
            for _ in range(steps):
                await asyncio.sleep(min(2, max(.15, duration))/steps)
                await self.send(dx, dy, 1)
        finally:
            await self.device.send(POINTER, bytes(4))

    async def scroll(self, dx=0, dy=0, **kw):
        if dx:
            w, h = self.gray().size
            await self.drag(w*.5, h*.5, w*.5+min(.4*w, max(-.4*w,dx)), h*.5)
            return
        if not dy:
            return
        # Send one short wheel gesture. Separated single ticks can snap back
        # between reports in a paginated scroll view.
        ticks = max(1, min(24, round(abs(dy)/35)))
        steps = math.ceil(ticks / 6)
        for _ in range(steps):
            await self.send(wheel=min(ticks, 6) * (1 if dy > 0 else -1))
            ticks -= 6
            await asyncio.sleep(.024)
        await self.send()
