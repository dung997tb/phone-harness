"""One authenticated local viewer. Video never waits for an input command."""
import asyncio
from collections import deque
from contextlib import suppress
from fractions import Fraction
import json
import time

import av
from aiohttp import WSMsgType, web
from pylibairplay import Codec

from reports import IDLE, KEYBOARD, connected, key_report


class Video:
    """Forward complete Annex B access units and keep latency bounded."""

    def __init__(self, screen):
        self.screen = screen
        self.pending = deque()
        self.available = asyncio.Event()
        self.direct = False
        self.encoder = None
        self.reset_encoder = True
        self.index = 0
        self.priming = False
        self.queued_bytes = 0
        packets = screen.take_startup()
        if packets:
            self.start(packets[0])
            self.pending.extend((False, data) for data in packets[1:])
            self.queued_bytes = sum(map(len, packets))
            self.priming = len(packets) > 1
        else:
            self.resync()
            self.priming = not screen.first_frame.is_set()

    def start(self, data):
        self.pending.clear()
        self.direct = True
        self.queued_bytes = len(data)
        self.started = time.monotonic()
        self.pending.append((True, data))
        self.available.set()

    def resync(self):
        # Never skip arbitrary P-frames. While waiting for another IDR, feed
        # only the latest decoded frame to a zero-delay H.264 encoder.
        self.direct = False
        self.priming = False
        self.queued_bytes = 0
        self.reset_encoder = True
        self.pending.clear()
        self.available.set()

    def forward(self, unit):
        if unit.codec == Codec.H264 and unit.keyframe:
            self.start(unit.data)
        elif not self.direct:
            self.available.set()
        elif (unit.codec != Codec.H264 or len(self.pending) >= (120 if self.priming else 8)
              or self.queued_bytes + len(unit.data) > 4 * 1024 * 1024
              or (self.priming and time.monotonic() - self.started > 1.5)):
            self.resync()
        else:
            self.pending.append((False, unit.data))
            self.queued_bytes += len(unit.data)
            self.available.set()

    def encode(self, frame):
        if not self.encoder or (self.encoder.width, self.encoder.height) != (frame.width, frame.height):
            enc = av.CodecContext.create("libx264", "w")
            enc.width, enc.height = frame.width, frame.height
            enc.pix_fmt = "yuv420p"
            enc.time_base = Fraction(1, 60)
            enc.options = {"preset": "ultrafast", "tune": "zerolatency", "crf": "20"}
            self.encoder = enc
        frame = frame.reformat(format="yuv420p")
        frame.pts = self.index
        self.index += 1
        packet, = self.encoder.encode(frame)
        return packet.is_keyframe, bytes(packet)

    async def send(self, ws):
        previous = None
        batch = 0
        while True:
            await self.available.wait()
            self.available.clear()
            if self.direct:
                self.encoder = None
                key, data = self.pending.popleft()
                self.queued_bytes -= len(data)
                if self.pending:
                    self.available.set()
                else:
                    self.priming = False
            elif self.screen.usable():
                if self.reset_encoder:
                    self.encoder = None
                    self.reset_encoder = False
                key, data = await asyncio.to_thread(self.encode, self.screen.frame)
                if self.direct or self.reset_encoder:
                    continue  # The native IDR arrived while encoding.
            else:
                continue
            if self.direct != previous:
                print("Live H.264:", "direct" if self.direct else "encoding until next keyframe", flush=True)
                previous = self.direct
            await ws.send_bytes(bytes([key]) + data)
            if self.priming:
                # AirPlay can deliver many frames in one callback before
                # asyncio schedules us. Keep the first IDR and let the client
                # decode the burst in small batches. Never pace live gestures.
                batch += 1
                if batch == 4:
                    batch = 0
                    # On Windows, Python 3.12's asyncio timer can fire up
                    # to 15.6 ms early. Use the high-resolution sleep off
                    # the event loop for this short startup interval.
                    await asyncio.to_thread(time.sleep, .008)


class LiveSession:
    def __init__(self, phone, ready, blocked):
        self.phone, self.ready, self.blocked = phone, ready, blocked
        self.busy = False
        self.stop = asyncio.Event()
        self.finished = asyncio.Event()

    async def close(self):
        self.stop.set()
        await self.finished.wait()

    async def release(self):
        try:
            if self.busy and self.phone.touch:
                await self.phone.touch.release()
        finally:
            self.busy = False

    async def input(self, event):
        kind = event.get("type")
        if kind == "release":
            await self.release()
            return
        if not self.ready.is_set() or self.blocked() or not self.phone.screen.usable():
            raise RuntimeError("Input unavailable")
        touch = self.phone.touch
        if kind == "touch" and touch:
            phase = event["phase"]
            if (phase == "down" and self.busy) or (phase != "down" and not self.busy):
                raise ValueError("Unexpected contact")
            self.busy = True
            await touch.contact(phase, event["x"], event["y"], event["width"], event["height"])
            self.busy = phase != "up"
        elif kind == "key" and not self.busy:
            key, modifiers = event["key"], event.get("modifiers", 0)
            if (not isinstance(key, str) or type(modifiers) is not int
                    or not 0 <= modifiers <= 15 or not connected(self.phone.device)):
                raise ValueError("Invalid key")
            report = key_report(key, modifiers)
            self.busy = True
            try:
                await self.phone.device.send(KEYBOARD, report)
            finally:
                try:
                    await self.phone.device.send(KEYBOARD, IDLE)
                finally:
                    self.busy = False
        else:
            raise ValueError("Unsupported live input")

    async def receive(self, ws, video):
        while not ws.closed:
            try:
                message = await ws.receive(timeout=5 if self.busy else None)
                if message.type != WSMsgType.TEXT:
                    return
                event = json.loads(message.data)
                if not isinstance(event, dict):
                    raise ValueError("Expected an input object")
                if event.get("type") == "resync":
                    video.resync()
                    continue
                started = time.perf_counter()
                await self.input(event)
                phase = event["phase"] if event["type"] == "touch" else event["type"]
                await ws.send_json({"type": "ack", "phase": phase,
                                    "ms": round((time.perf_counter() - started) * 1000, 1)})
            except (KeyError, ValueError, TypeError, RuntimeError, OSError):
                await self.release()
                await ws.send_json({"type": "rejected"})

    async def stream(self, ws, video):
        await self.ready.wait()
        await ws.send_json({"type": "ready", "touch": self.phone.touch is not None})
        await video.send(ws)

    async def run(self, request):
        ws = web.WebSocketResponse(compress=False, max_msg_size=1024, heartbeat=5, timeout=1)
        screen = self.phone.screen
        tasks = []
        try:
            await ws.prepare(request)
            video = Video(screen)
            screen.forward = video.forward
            tasks = [asyncio.create_task(coro) for coro in (
                self.stream(ws, video), self.receive(ws, video), self.stop.wait(), screen.ended.wait())]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except ConnectionResetError:
            # The viewer can close while a video packet is being written.
            pass
        finally:
            screen.forward = None
            for task in tasks:
                task.cancel()
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
                await self.release()
            finally:
                self.finished.set()
                if ws.prepared:
                    with suppress(ConnectionResetError):
                        await ws.close()
        return ws
