"""One local window with independent, muted iPhone previews."""
import asyncio
import contextlib
from functools import partial
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

from aiohttp import WSMsgType, web

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and HERE.name == "windows":
    sys.path.insert(0, str(HERE.parent / "shared"))

import airplay
from live import Video
from controls import Controls, PreviewRadio
from windows_devices import Directory
from windows_preview_audio import PUBLISH_TIMEOUT, WITHDRAW_TIMEOUT, PreviewReceiver

LOG_LIMIT = 64 * 1024
SHUTDOWN_TIMEOUT = PUBLISH_TIMEOUT + WITHDRAW_TIMEOUT + 2
WORKER_READY_TIMEOUT = PUBLISH_TIMEOUT + 12


def notice(message):
    # Only lifecycle events and opt-in numeric counters. The receiver prints a pairing code
    # to stdout, so keep its output separate from all launcher diagnostics.
    if sys.stderr:
        print(message, file=sys.stderr, flush=True)


class PreviewScreen(airplay.Screen):
    def __init__(self, slot=1):
        super().__init__()
        self.slot = slot
        self.started = time.monotonic()
        self.published = asyncio.Event()
        self.audio_packets = 0
        self.end_reason = None

    def close(self, reason=None):
        if not self.ended.is_set() and reason in ("control_lost", "video_lost"):
            self.end_reason = reason
        super().close(reason)

    def count_audio(self):
        self.audio_packets += 1


async def receive_preview(screen, ready):
    async def published(source, name, pin):
        # airplay.serve's two-second startup wait doesn't guarantee Bonjour
        # registration. Never show the receiver and PIN before it succeeds.
        await screen.published.wait()
        await ready(source, name, pin)

    factory = partial(PreviewReceiver, notice=notice, count_packet=screen.count_audio,
                      published=screen.published)
    # A unique name also gives each receiver its own AirPlay device identity.
    # Bind first, then advertise the port actually allocated by Windows.
    pc = socket.gethostname().split(".")[0][:24]
    name = f"Phone Harness {screen.slot} - {pc}"
    await airplay.serve(screen, published, name=name, port=0,
                        receiver_factory=factory, session_timeout=None)


def preferences(data):
    # Ignore the retired audio option in old settings files and window messages.
    if isinstance(data, dict) and data.get("theme") in ("system", "light", "dark"):
        return {"theme": data["theme"]}
    raise ValueError("Invalid preview preferences")


class Watch:
    def __init__(self, receive=receive_preview, make_device=None, preferences_path=None, log_path=None):
        self.receive = receive
        self.make_device = make_device
        self.log_path = log_path
        # Explicitly saved labels live separately from the window theme.
        self.preferences_path = preferences_path
        self.options = {"theme": "system"}
        if preferences_path:
            with contextlib.suppress(OSError, ValueError):
                saved = json.loads(preferences_path.read_text(encoding="utf-8"))
                self.options = preferences(saved)
        self.stats = os.environ.get("PHONE_HARNESS_PREVIEW_STATS") == "1"
        self.ticket = secrets.token_urlsafe(32)
        self.host = ""
        self.viewers = {}
        self.window_connected = False
        self.directory = Directory(preferences_path.with_name("windows-devices.json")
                                   if preferences_path else None)
        self.radio = PreviewRadio(self.directory)
        self.closed = asyncio.Event()
        self.close_timer = None

    def record(self, event, screen=None):
        # Fixed lifecycle labels and numeric counters only. Never log raw
        # requests, exception messages, connection details or media.
        if not self.log_path:
            return
        line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + event
        if screen:
            elapsed = time.monotonic() - screen.started
            line += (f" slot={screen.slot} seconds={elapsed:.1f} frames={screen.count}"
                     f" errors={screen.errors} packets={screen.audio_packets}")
        with contextlib.suppress(OSError):
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size >= LOG_LIMIT:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
            with self.log_path.open("a", encoding="utf-8") as out:
                out.write(line + "\n")

    async def configure(self, ws, event):
        self.options = preferences(event)
        if self.preferences_path:
            try:
                self.preferences_path.parent.mkdir(parents=True, exist_ok=True)
                self.preferences_path.write_text(json.dumps(self.options), encoding="utf-8")
            except OSError:
                await ws.send_json({"unsaved": True})

    async def manage_devices(self, ws, event, slot, controls=None, shown=False):
        result = {}
        action = event["type"]
        try:
            if action == "save":
                if not shown or not controls or not controls.screen.usable():
                    raise ValueError("Wait for live video before saving this phone.")
                peer = controls.device.bound if controls.device else None
                self.directory.save(slot, event.get("name"), peer)
            elif action in ("rename", "remove"):
                self.directory.edit(event.get("id"), event.get("name"), action == "remove")
            if self.directory.read_error:
                raise ValueError("Saved phones could not be loaded. Your file was left unchanged.")
            result["deviceAction"] = action
        except ValueError as exc:
            result["deviceError"] = str(exc)
        except OSError:
            result["deviceError"] = "Windows couldn't save the change. Try again."
        await ws.send_json({"devices": self.directory.public(), **result})

    async def start(self):
        app = web.Application(client_max_size=1024)
        app.router.add_get("/", self.page)
        app.router.add_get("/watch.js", self.page)
        app.router.add_get("/workspace.js", self.page)
        app.router.add_get("/video", self.channel)
        app.router.add_get("/video/{slot:[1-9][0-9]{0,3}}", self.channel)
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=4)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        self.host = "127.0.0.1:" + str(self.runner.addresses[0][1])
        self.close_timer = asyncio.get_running_loop().call_later(45, self.closed.set)
        return "http://" + self.host + "/#" + self.ticket

    async def page(self, req):
        if req.host != self.host:
            raise web.HTTPForbidden()
        script = req.path in ("/watch.js", "/workspace.js")
        return web.Response(
            body=(HERE / (req.path[1:] if script else "index.html")).read_bytes(),
            content_type="text/javascript" if script else "text/html", charset="utf-8",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; "
                    "style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
                    "frame-ancestors 'none'; form-action 'none'; connect-src ws://" + self.host,
            },
        )

    async def preview(self, ws, screen):
        async def ready(source, name, pin):
            video = Video(source)
            source.forward = video.forward
            try:
                await ws.send_json({"state": "ready", "name": name, "pin": pin, "stats": self.stats})
                self.record("receiver_ready", screen)
                notice("Screen Mirroring ready.")
                await video.send(ws)
            finally:
                source.forward = None

        try:
            await self.receive(screen, ready)
            if screen.end_reason:
                return screen.end_reason
            return "disconnected" if screen.count else "no_video"
        except TimeoutError:
            return "startup_timeout"
        except OSError:
            return "unavailable"
        except Exception:
            return "failed"
        finally:
            screen.close()

    async def stream(self, ws, slot):
        screen = PreviewScreen(slot)
        self.record("start_mute", screen)
        starting = {"state": "starting"}
        if slot in self.directory.sessions:
            starting["devices"] = self.directory.public()
        await ws.send_json(starting)
        async with Controls(screen, ws, self.make_device, notice, self.radio) as controls:
            feed = asyncio.create_task(self.preview(ws, screen))
            reader = asyncio.create_task(ws.receive())
            ended = asyncio.create_task(screen.ended.wait())
            shown = False
            try:
                while not feed.done():
                    await asyncio.wait([reader, feed, ended], return_when=asyncio.FIRST_COMPLETED)
                    if screen.ended.is_set() or feed.done():
                        break
                    msg = reader.result()
                    if msg.type != WSMsgType.TEXT:
                        return None
                    if msg.data == "stop":
                        self.record("stop_requested", screen)
                        return "ended"
                    if msg.data == "displayed":
                        if not shown:
                            notice("Chrome displayed the first frame.")
                            self.record("frame_displayed", screen)
                            shown = True
                    elif msg.data == "stale":
                        if shown:
                            self.record("video_stale", screen)
                            shown = False
                            await controls.handle({"type": "release"}, False)
                    elif msg.data == "fitted":
                        notice("Window fitted.")
                    else:
                        event = json.loads(msg.data)
                        if not isinstance(event, dict):
                            return None
                        if event.get("type") == "preferences":
                            await self.configure(ws, event)
                        elif event.get("type") in ("devices", "save", "rename", "remove"):
                            await self.manage_devices(ws, event, slot, controls, shown)
                        elif self.stats and event.get("type") == "stats":
                            drawn, errors = event.get("drawn"), event.get("errors")
                            if not all(type(n) is int and 0 <= n < 2**31 for n in (drawn, errors)):
                                return None
                            notice(f"Preview frames decoded={screen.count} drawn={drawn} "
                                   f"receiver_errors={screen.errors} browser_errors={errors} "
                                   f"audio_packets={screen.audio_packets}")
                        elif event.get("type") in ("enable", "release", "touch", "key", "home",
                                                   "targets", "target", "unbind"):
                            await controls.handle(event, shown)
                        else:
                            return None
                    reader = asyncio.create_task(ws.receive())
                if not feed.done():
                    # Drop input and clear the picture before a slow network
                    # cleanup. Start Again is offered only after teardown.
                    self.record("receiver_stopping", screen)
                    await ws.send_json({"state": "stopping"})
            finally:
                reader.cancel()
                ended.cancel()
                if not feed.done() and not screen.ended.is_set():
                    feed.cancel()
                async with controls.lock:
                    await controls.disarm()
                await asyncio.gather(reader, ended, return_exceptions=True)
                if not feed.done():
                    await asyncio.wait([feed], timeout=SHUTDOWN_TIMEOUT)
                if not feed.done():
                    self.record("shutdown_timeout", screen)
                    feed.cancel()
                    # Don't start a second receiver over a stuck one.
                    await ws.close()
            if not feed.done() or feed.cancelled():
                return None
            result = feed.result()
            self.record(result, screen)
            return result

    async def channel(self, req):
        if req.host != self.host or req.headers.get("Origin") != "http://" + self.host:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(heartbeat=12, max_msg_size=1024, compress=False)
        await ws.prepare(req)
        try:
            auth = await ws.receive(timeout=5)
        except asyncio.TimeoutError:
            await ws.close()
            return ws
        slot = int(req.match_info.get("slot", "1"))
        if (auth.type != WSMsgType.TEXT or not secrets.compare_digest(
                auth.data.encode(), self.ticket.encode()) or slot in self.viewers
                or (slot != 1 and not self.window_connected)):
            await ws.close(code=1008)
            return ws
        self.close_timer.cancel()
        # A new tab can still be authenticating as the previous one closes.
        self.window_connected = True
        self.viewers[slot] = ws
        notice("Local browser connected.")
        self.record("window_connected")
        try:
            await ws.send_json({"state": "idle", "pc": socket.gethostname().split(".")[0],
                                "devices": self.directory.public(), **self.options})
            # An idle window owns no AirPlay listener or Bluetooth device.
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                event = json.loads(msg.data) if msg.data.startswith("{") else {}
                if not isinstance(event, dict):
                    break
                kind = event.get("type")
                if msg.data == "start" or kind == "start":
                    if kind == "start":
                        try:
                            self.directory.reconnect(slot, event.get("id"))
                        except ValueError as exc:
                            await ws.send_json({"startRejected": True, "deviceError": str(exc),
                                                "devices": self.directory.public()})
                            continue
                    try:
                        state = await self.stream(ws, slot)
                    finally:
                        self.directory.sessions.pop(slot, None)
                    if state is None or ws.closed:
                        break
                    notice("Preview stopped: " + state)
                    self.record("session_closed")
                    await ws.send_json({"state": state, "devices": self.directory.public()})
                elif kind == "preferences":
                    await self.configure(ws, event)
                elif kind in ("devices", "save", "rename", "remove"):
                    await self.manage_devices(ws, event, slot)
        except (ConnectionError, asyncio.TimeoutError, ValueError):
            self.record("window_connection_error")
        finally:
            if isinstance(ws.exception(), TimeoutError):
                self.record("window_timeout")
            else:
                self.record("window_disconnected")
            del self.viewers[slot]
            if not self.viewers:
                self.close_timer = asyncio.get_running_loop().call_later(3, self.closed.set)
            await ws.close()
        return ws

    async def stop(self):
        self.close_timer.cancel()
        for ws in list(self.viewers.values()):
            await ws.close()
        await self.runner.cleanup()


class ReceiverPipe:
    """The only output of a receiver subprocess is its private pipe to the window."""

    def __init__(self, screen, output):
        self.screen = screen
        self.output = output

    async def send_json(self, event):
        self.output.write(json.dumps(event).encode() + b"\n")
        self.output.flush()

    async def send_bytes(self, packet):
        screen = self.screen
        frame = screen.frame
        # The parent needs dimensions and freshness to validate gestures,
        # but never decodes media. Send the original compressed packet.
        metadata = [len(packet), frame.width if frame else 0, frame.height if frame else 0,
                    screen.updated, screen.count, screen.errors, screen.audio_packets]
        self.output.write(json.dumps(metadata).encode() + b"\n")
        self.output.write(packet)
        self.output.flush()


async def receiver_worker(slot, output):
    screen = PreviewScreen(slot)
    pipe = ReceiverPipe(screen, output)
    feed = asyncio.create_task(Watch().preview(pipe, screen))
    # Closing the parent's stdin handle also cleans up after a window crash.
    stop = asyncio.create_task(asyncio.to_thread(sys.stdin.buffer.read, 1))
    ended = asyncio.create_task(screen.ended.wait())
    try:
        await asyncio.wait([feed, stop, ended], return_when=asyncio.FIRST_COMPLETED)
        if not stop.done() and not feed.done():
            await pipe.send_json({"stopping": True})
            await asyncio.wait([feed, stop], return_when=asyncio.FIRST_COMPLETED)
        if feed.done() and not stop.done():
            await pipe.send_json({"result": feed.result()})
    finally:
        ended.cancel()
        feed.cancel()
        await asyncio.gather(feed, ended, return_exceptions=True)


def run_worker(slot):
    # AirPlay prints the pairing code to stdout. Keep it off the protocol
    # stream and out of logs, just as in the standalone launcher.
    output = sys.stdout.buffer
    logging.disable(logging.CRITICAL)
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        asyncio.run(receiver_worker(slot, output))


class DesktopWatch(Watch):
    """Keep native AirPlay and video processing out of the Bluetooth/UI process."""

    def command(self, slot):
        if getattr(sys, "frozen", False):
            # The installed executable contains the worker and its Python runtime.
            return [sys.executable, "--worker", str(slot)]
        return [sys.executable, "-B", "-u", str(HERE / "watch.py"), str(slot)]

    async def preview(self, ws, screen):
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command(screen.slot), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            line = await asyncio.wait_for(proc.stdout.readline(), WORKER_READY_TIMEOUT)
            while line:
                event = json.loads(line)
                if isinstance(event, list):
                    size, width, height, updated, count, errors, packets = event
                    if not 0 < size <= 32 * 1024 * 1024:
                        return "failed"
                    data = await proc.stdout.readexactly(size)
                    if width and height:
                        screen.frame = SimpleNamespace(width=width, height=height)
                        screen.updated = updated
                    screen.count, screen.errors, screen.audio_packets = count, errors, packets
                    await ws.send_bytes(data)
                elif "result" in event:
                    return event["result"]
                elif event.get("stopping"):
                    screen.close()
                elif event.get("state") == "ready":
                    self.record("receiver_ready", screen)
                    await ws.send_json(event)
                else:
                    return "failed"
                line = await proc.stdout.readline()
            return "failed"
        except asyncio.TimeoutError:
            return "startup_timeout"
        except (OSError, EOFError, ValueError, TypeError, AttributeError):
            return "failed"
        finally:
            screen.close()
            if proc is not None:
                try:
                    # Drain pending video while the child withdraws discovery.
                    proc.stdin.close()
                    async with asyncio.timeout(SHUTDOWN_TIMEOUT - 1):
                        while await proc.stdout.read(65536):
                            pass
                        await proc.wait()
                except (OSError, TimeoutError):
                    self.record("receiver_cleanup_interrupted", screen)
                finally:
                    if proc.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            proc.kill()
                        await proc.wait()
                    if proc.returncode:
                        self.record(f"receiver_exit_{proc.returncode}", screen)


def chrome_path():
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if key in os.environ:
            candidate = Path(os.environ[key]) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if candidate.is_file():
                return str(candidate)
    raise FileNotFoundError("Google Chrome is required for this preview.")


async def preview():
    """Run in the receiver process, without publishing a CLI session."""
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            await open_window()
    finally:
        logging.disable(previous)


async def open_window():
    from windows_ble import Keyboard
    chrome = chrome_path()
    settings = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "phone-harness" / "BetterMirroring.json"
    watch = DesktopWatch(make_device=Keyboard, preferences_path=settings, log_path=settings.with_name("preview.log"))
    watch.record("app_start")
    url = await watch.start()
    try:
        # Chrome needs its own DLLs, not the frozen receiver's search path.
        frozen = getattr(sys, "frozen", False)
        if frozen:
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            subprocess.Popen([chrome, "--window-size=430,880", "--app=" + url],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            if frozen:
                ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
        await watch.closed.wait()
    finally:
        await watch.stop()
        watch.record("app_exit")


if (__name__ == "__main__" and len(sys.argv) == 2 and sys.argv[1].isdecimal()
        and 0 < int(sys.argv[1]) <= 9999):
    run_worker(int(sys.argv[1]))
