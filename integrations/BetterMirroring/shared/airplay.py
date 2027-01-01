"""Receive the iPhone display in memory and read text with Windows OCR."""
import asyncio
import logging
import secrets
import socket
import sys
import tempfile
import time
from pathlib import Path

import av
from pylibairplay import Codec, Receiver


class Screen:
    """Keep the last decoded frame; convert pixels only on demand."""

    def __init__(self):
        self.decoder = None
        self.frame = None
        self.count = 0
        self.updated = 0.0
        self.errors = 0
        self.first_frame = asyncio.Event()
        self.ended = asyncio.Event()
        self.forward = None
        self.keyframe = None
        self.startup = []
        self.startup_until = 0.0

    def video(self, unit):
        if self.ended.is_set():
            return
        try:
            if self.decoder is None:
                if not unit.keyframe:
                    return
                self.decoder = av.CodecContext.create(unit.codec.value, "r")
                self.decoder.thread_count = 1
            for frame in self.decoder.decode(av.Packet(unit.data)):
                self.frame = frame
                self.count += 1
                self.updated = time.monotonic()
                if self.count == 1:
                    self.first_frame.set()
                    self.startup_until = self.updated + .25
                    print("Live:", self.status(), flush=True)
        except av.error.FFmpegError:
            self.decoder = None
            self.frame = None
            self.keyframe = None
            self.startup = None
            self.errors += 1
            if self.errors == 1:
                print("Waiting for a new video keyframe.", flush=True)
            return
        self.keyframe = unit.data if unit.keyframe and unit.codec == Codec.H264 else None
        if self.forward:
            self.forward(unit)
        elif self.startup is not None:
            # The local endpoint is published after we decode the first frame.
            # Bridge that brief handshake without losing the initial IDR.
            if self.keyframe:
                self.startup.clear()
            if (unit.codec != Codec.H264 or time.monotonic() > self.startup_until
                    or len(self.startup) >= 12
                    or sum(map(len, self.startup)) + len(unit.data) > 2 * 1024 * 1024):
                self.startup = None
            elif self.startup or self.keyframe:
                self.startup.append(unit.data)

    def take_startup(self):
        packets, self.startup = self.startup, None
        if self.keyframe:
            return [self.keyframe]
        if packets and time.monotonic() <= self.startup_until:
            return packets
        return []

    def usable(self, max_age=75):
        # AirPlay can idle on a static screen until the clock changes.
        return (not self.ended.is_set() and self.frame is not None and
                time.monotonic() - self.updated < max_age)

    def status(self):
        if self.ended.is_set():
            return "Disconnected"
        if self.frame is None:
            return f"Waiting for video. Decode errors: {self.errors}"
        return f"{self.frame.width}x{self.frame.height}, {self.count} frames decoded"

    def close(self, reason=None):
        self.forward = None
        self.frame = self.decoder = self.keyframe = self.startup = None
        self.ended.set()

    async def text(self):
        if self.frame is None:
            raise RuntimeError(self.status())
        rows = await recognize(self.frame.to_image())
        if self.ended.is_set():
            raise RuntimeError("Disconnected")
        return rows


async def recognize(image):
    """Local Windows OCR. Return the center coordinates used by screen()."""
    if sys.platform != "win32":
        raise RuntimeError("This OCR implementation requires Windows.")
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if not engine:
        raise RuntimeError("Windows has no OCR language for this user.")
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        image.convert("L").tobytes(), BitmapPixelFormat.GRAY8, image.width, image.height)
    try:
        result = await engine.recognize_async(bitmap)
        rows = []
        for line in result.lines:
            boxes = [word.bounding_rect for word in line.words]
            if not boxes:
                continue
            x0, y0 = min(b.x for b in boxes), min(b.y for b in boxes)
            x1 = max(b.x + b.width for b in boxes)
            y1 = max(b.y + b.height for b in boxes)
            rows.append(dict(text=line.text, x=(x0+x1)/2, y=(y0+y1)/2,
                             w=x1-x0, h=y1-y0, source="pixels", confidence=None))
        return rows
    finally:
        bitmap.close()


def route():
    # Find the default interface. UDP connect sends no packets.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]


async def serve(screen, interact, *, name=None, port=7000, receiver_factory=None, session_timeout=600):
    """Run until disconnect or cancellation. The Windows CLI also limits the local control session."""
    logging.getLogger("pylibairplay").setLevel(logging.ERROR)
    ip = route()
    name = name or "Phone Harness " + socket.gethostname().split(".")[0][:24]
    pin = str(secrets.randbelow(9000) + 1000)
    with tempfile.TemporaryDirectory(prefix="phone-harness-") as tmp:
        started = False

        def on_session(info):
            nonlocal started
            if started:
                print("AirPlay session changed. Stopping.", flush=True)
                screen.close()
                return
            started = True
            print("Phone connected. Waiting for video.", flush=True)

        factory = receiver_factory or Receiver
        rx = factory(name=name, bind=ip, port=port, pin=pin, state_path=str(Path(tmp)/"state.json"))
        rx.on_video = screen.video
        rx.on_session = on_session
        rx.on_end = screen.close
        server = asyncio.create_task(rx.serve())
        tasks = [server, asyncio.create_task(screen.ended.wait())]
        try:
            address = f"{ip}:{rx.port}" if rx.port else ip
            limit = f" Maximum receiver time is {session_timeout / 60:g} minutes." if session_timeout is not None else ""
            print(f"Starting {name} on {address}.{limit}", flush=True)
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED, timeout=2)
            if server.done():
                await server
                return
            if screen.ended.is_set():
                return
            print(f"Control Center > Screen Mirroring > {name}. If prompted, enter {pin} on the phone.",
                  flush=True)
            tasks.append(asyncio.create_task(interact(screen, name, pin)))
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED, timeout=session_timeout)
            for task in done:
                await task
        finally:
            screen.close()
            for task in tasks[1:]:
                task.cancel()
            await asyncio.gather(*tasks[1:], return_exceptions=True)
            # On 3.12, waiting for serve_forever first can deadlock on the
            # phone's open connection. Close listeners first. asyncio.run
            # cancels remaining per-connection tasks together on exit.
            await rx.close()
            server.cancel()
            await asyncio.wait([server], timeout=.5)
            print("Receiver stopped. Frame released.", flush=True)
