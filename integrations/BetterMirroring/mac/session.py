"""One AirPlay session and the input mapping for the Mac preview."""
import asyncio
import secrets
import tempfile
import threading
from pathlib import Path

from airplay import Screen, serve
from stream import PreviewReceiver
from digitizer import EMPTY, TOUCH, coordinates, finger
from reports import IDLE, KEYBOARD, key_report, keys

APP_NAME = "BetterMirroring"


class Session:
    def __init__(self):
        self.screen = Screen()
        self.receiver = None
        self.name = APP_NAME + " " + secrets.token_hex(2).upper()
        self.pin = self.error = None
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.loop = None
        self.stopping = False
        self.previous_end = None
        self._state_path = None

    def run(self):
        try:
            # Keep the library's accessory identity for this tab only. Each
            # stream still has its own code, sockets, callbacks and decoder.
            with tempfile.TemporaryDirectory(prefix="bettermirroring-") as folder:
                self._state_path = str(Path(folder) / "state.json")
                while not self.stopping:
                    # Let asyncio.run drain all connections before advertising
                    # the same receiver again. Old callbacks own the old Screen.
                    asyncio.run(self.receive())
                    reason = getattr(self.receiver, "end_reason", None)
                    if self.stopping or not reason or not (self.screen.count or self.previous_end):
                        break
                    if self.screen.count:
                        at = self.receiver.ended_at
                        when = at.strftime(" · %Y-%m-%d %H:%M:%S UTC") if at else ""
                        self.previous_end = f"{reason}{when}\n{self.playback_status()}"
                    self.pin = self.receiver = None
                    self.screen = Screen()
        except Exception as exc:
            self.error = str(exc) or "The receiver stopped."

    async def receive(self):
        self.loop = asyncio.get_running_loop()
        if self.stopping:
            return
        # Bind the control port atomically before publishing its Bonjour record.
        await serve(self.screen, self.listening, name=self.name, port=0,
                    receiver_factory=self.make_receiver, session_timeout=None)

    def make_receiver(self, **kwargs):
        if self._state_path:
            kwargs["state_path"] = self._state_path
        self.receiver = PreviewReceiver(**kwargs)
        return self.receiver

    def playback_status(self):
        audio = self.receiver and self.receiver.audio
        track = "Audio muted"
        if audio and audio.packets:
            track += f" · {audio.packets:,} audio packets discarded"
        return f"{self.screen.count:,} video frames · {track}"

    async def listening(self, screen, name, pin):
        self.pin = pin
        await screen.ended.wait()

    def request_stop(self):
        """Let the receiver finish its Bonjour withdrawal off the UI thread."""
        self.stopping = True
        if self.loop and self.worker.is_alive():
            try:
                self.loop.call_soon_threadsafe(self.screen.close)
            except RuntimeError:  # loop exited during shutdown
                pass

    def stop(self):
        self.request_stop()
        self.worker.join(timeout=3)


def map_point(point, view, pixels):
    """AppKit bottom-left points to upper-left frame pixels, excluding letterboxing."""
    x, y = point
    w, h = view
    width, height = pixels
    if w <= 0 or h <= 0 or width >= height:
        return None
    scale = min(w / width, h / height)
    x = (x - (w - width * scale) / 2) / scale
    y = (h - y - (h - height * scale) / 2) / scale
    if 0 <= x < width and 0 <= y < height:
        return coordinates(x, y, width, height)
    return None


SPECIAL_KEYS = {
    36: "Enter", 76: "Enter", 48: "Tab", 51: "Backspace", 53: "Escape",
    117: "Delete", 123: "ArrowLeft", 124: "ArrowRight", 125: "ArrowDown", 126: "ArrowUp",
}


class Controls:
    """The window arms a single pair of connections. No input replay after a drop."""
    def __init__(self, device, screen, size):
        self.device = device
        self.screen = screen
        self.size = size
        self.point = None

    def valid(self):
        frame = self.screen.frame
        return (self.device.ready() and self.screen.usable() and frame is not None
                and self.size == (frame.width, frame.height) and frame.width < frame.height)

    def key(self, code, text):
        if self.valid():
            report = key_report(SPECIAL_KEYS.get(code, text))
            self.device.send(KEYBOARD, report)
            self.device.send(KEYBOARD, IDLE)

    def shortcut(self, combo):
        if self.valid():
            for packet in keys(combo):
                self.device.send(KEYBOARD, packet)

    def contact(self, phase, point, view):
        if not self.valid():
            self.release()
            return
        if phase == "down":
            self.release()
        elif self.point is None:
            return
        mapped = map_point(point, view, self.size)
        if mapped is None:
            self.release()
            return
        if self.point != mapped:
            self.device.send(TOUCH, finger(mapped))
            self.point = mapped
        if phase == "up":
            self.release()

    def release(self):
        if self.point is not None:
            self.device.send(TOUCH, finger(self.point, down=False))
            self.device.send(TOUCH, EMPTY)
            self.point = None
