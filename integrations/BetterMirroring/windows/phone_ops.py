"""Phone Harness transport operations for a single live Windows session."""
import asyncio
import base64
import io
import re

from gestures import Pointer
from digitizer import Touch
from navigation import launch, send
from reports import connected, keys, strokes

OPS = ("screen.bounds", "screen.require", "screen.capture", "screen.text", "screen.text_pixels",
       "session.state", "session.require", "input.tap", "input.press", "input.drag",
       "input.scroll", "input.keys", "input.text", "nav.home", "nav.recents", "apps.launch",
       "input.pointer_move", "input.drag_relative")


class Phone:
    def __init__(self, device, screen):
        self.device, self.screen = device, screen
        self.pointer = Pointer(device, screen)
        self.touch = Touch(device, screen) if getattr(device, "touch", False) else None

    def bounds(self):
        frame = self.screen.frame
        return dict(x=0, y=0, w=frame.width, h=frame.height, id="local-iphone")

    async def op(self, op, **kw):
        screen = self.screen
        ready = screen.usable() and connected(self.device)
        if op == "session.state":
            return "ready" if ready else "disconnected"
        if not ready:
            raise RuntimeError("Check Screen Mirroring and Bluetooth on the same iPhone.")
        if op in ("screen.require", "screen.bounds", "session.require"):
            return self.bounds()
        if op == "screen.capture":
            buf = io.BytesIO()
            screen.frame.to_image().save(buf, format="PNG")
            return dict(bounds=self.bounds(), png_b64=base64.b64encode(buf.getvalue()).decode())
        if op in ("screen.text", "screen.text_pixels"):
            return await screen.text()
        if op == "apps.launch":
            name = kw["name"]
            await launch(self.device, screen, name)
            return name
        if op in ("input.pointer_move", "input.drag_relative"):
            await self.pointer.relative(kw["dx"], kw["dy"], kw.get("steps", 1),
                                        drag=op == "input.drag_relative")
            return
        if op in ("input.keys", "nav.home", "nav.recents"):
            combo = {"nav.home":"cmd+h","nav.recents":"cmd+tab"}.get(op, kw.get("combo"))
            await send(self.device, screen, keys(combo))
        elif op == "input.text":
            text = kw["s"]
            if not isinstance(text, str) or len(text) > 1000 or re.search(r"[\r\n]",text):
                raise ValueError("Type up to 1000 characters at a time. Send Return separately.")
            await send(self.device, screen, strokes(text),
                       delay=max(.018, min(.1, float(kw.get("delay",.03)))))
        elif op in ("input.tap", "input.press"):
            await (self.touch or self.pointer).click(kw["x"], kw["y"], kw.get("duration", .09))
        elif op == "input.drag":
            await (self.touch or self.pointer).drag(**kw)
        elif op == "input.scroll":
            await (self.touch or self.pointer).scroll(**kw)
        else:
            raise ValueError("Unsupported local phone operation.")
        await asyncio.sleep(.4)
