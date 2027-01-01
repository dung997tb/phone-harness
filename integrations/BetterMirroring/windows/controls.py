"""One Windows HID service with an exclusive Bluetooth target per mirror."""
import asyncio
import contextlib
import secrets
import time

from live import LiveSession
from phone_ops import Phone
from reports import HOME, KEYBOARD, connected
from digitizer import TOUCH
from windows_devices import Directory, peer_key


class PreviewRadio:
    """Advertise once and keep serving the other phone when a session ends."""

    def __init__(self, directory=None):
        self.lock = asyncio.Lock()
        self.keyboard = None
        self.links = set()
        self.multiple = False
        self.directory = directory or Directory()
        self.tokens = {}
        self.names = {}

    async def open(self, make_device, slot=None):
        async with self.lock:
            if self.keyboard is None:
                keyboard = make_device(touch=True, home=True)
                try:
                    await keyboard.create()
                    await keyboard.advertise()
                except BaseException:
                    with contextlib.suppress(Exception):
                        keyboard.stop()
                    raise
                self.keyboard = keyboard
            link = PhoneLink(self, slot)
            self.links.add(link)
            if len(self.links) > 1:
                self.multiple = True
            return link

    def close(self, link):
        self.links.remove(link)
        if not self.links:
            keyboard, self.keyboard = self.keyboard, None
            self.multiple = False
            self.tokens.clear()
            self.names.clear()
            keyboard.stop()

    def subscriptions(self):
        clients = self.keyboard.clients()
        connected_ids = set().union(*clients.values())
        for peer in self.tokens.keys() - connected_ids:
            del self.tokens[peer]
            self.names.pop(peer, None)
        for peer in connected_ids - self.tokens.keys():
            self.tokens[peer] = secrets.token_hex(12)
        return clients

    async def resolve_names(self):
        lookup = getattr(self.keyboard, "device_name", None)
        if not lookup:
            return

        async def resolve(peer, token):
            try:
                name = await asyncio.wait_for(lookup(peer), .75)
                if name and name.isprintable() and self.tokens.get(peer) == token:
                    self.names[peer] = name.strip()[:60]
            except (OSError, ValueError, RuntimeError):
                pass  # Some Bluetooth drivers supply only an opaque device ID.

        await asyncio.gather(*(resolve(p, token) for p, token in self.tokens.items()
                               if p not in self.names))


class PhoneLink:
    """Expose just one client's subscriptions to the existing single-phone input code."""

    touch = True

    def __init__(self, radio, slot):
        self.radio = radio
        self.slot = slot
        self.choice = None
        self.candidate_token = None
        self.active_id = None
        self.bound = None
        self.offer = None

    def owner(self, peer):
        for link in self.radio.links:
            if link is not self and link.bound == peer:
                return link.slot or -1
        book = self.radio.directory
        saved = book.find(peer_key(peer))
        owner = book.owner(saved) if saved else None
        return owner if owner != self.slot else None

    def choices(self):
        peers = self.radio.subscriptions()
        book = self.radio.directory
        expected = book.expected(self.slot)
        choices = []
        for peer, token in self.radio.tokens.items():
            fingerprint = peer_key(peer)
            saved = book.find(fingerprint)
            name = book.saved[saved]["name"] if saved else self.radio.names.get(peer, "Bluetooth device")
            owner = self.owner(peer)
            blocked = ""
            if owner:
                blocked = f"In use on iPhone {owner}"
            elif ((expected and fingerprint != expected) or
                  (saved and self.slot in book.sessions and not expected)):
                blocked = "Different saved phone"
            elif peer not in peers[KEYBOARD] or peer not in peers.get(TOUCH, {}):
                blocked = "Waiting for input"
            choices.append({"value": token, "name": name, "code": fingerprint[-4:].upper(),
                            "blocked": blocked, "selected": self.active_id == peer, "saved": bool(saved)})
        return sorted(choices, key=lambda c: (c["name"].casefold(), c["code"]))

    def choose(self, token):
        if token and not any(c["value"] == token and not c["blocked"] for c in self.choices()):
            return False
        self.bound = self.active_id = self.candidate_token = self.offer = None
        self.choice = token or None
        return True

    def refresh(self):
        # Only a confirmed binding persists. A changing candidate invalidates
        # the confirmation shown in the window, even if both phones are ready.
        peers = self.radio.subscriptions()
        book = self.radio.directory
        expected = book.expected(self.slot)
        all_ids = self.radio.tokens
        free = {peer for peer in all_ids if not self.owner(peer)}
        if expected:
            free = {peer for peer in free if peer_key(peer) == expected}
        elif self.slot in book.sessions:
            free = {peer for peer in free if not book.find(peer_key(peer))}
        if self.bound is not None:
            if (self.bound not in peers[KEYBOARD] or self.bound not in free
                    or self.candidate_token != all_ids.get(self.bound)
                    or (not self.choice and not expected and not self.radio.multiple and len(all_ids) > 1)):
                return "changed"
            free = {self.bound}
        elif self.choice:
            free = {peer for peer in free if all_ids[peer] == self.choice}
        candidate = next(iter(free)) if len(free) == 1 else None
        if candidate != self.active_id or all_ids.get(candidate) != self.candidate_token:
            self.active_id = candidate
            self.candidate_token = all_ids.get(candidate)
            self.offer = secrets.token_hex(12) if candidate is not None else None
        if len(free) > 1:
            return "ambiguous"
        if not free:
            if expected:
                return "saved_offline"
            if self.choice:
                return "changed"
            return "in_use" if all_ids else "waiting"
        if candidate not in peers[KEYBOARD]:
            return "waiting"
        return None

    def confirm(self, offer):
        # No await between checking availability and claiming this target.
        if self.refresh() or not self.offer or self.offer != offer:
            return False
        if self.slot is not None:
            self.radio.directory.associate(self.slot, self.active_id)
        self.bound = self.active_id
        return True

    def clients(self):
        return {rid: {self.active_id} if self.active_id in peers else set()
                for rid, peers in self.radio.keyboard.clients().items()}

    async def send(self, rid, report):
        if (self not in self.radio.links or not self.bound or self.bound != self.active_id
                or self.radio.tokens.get(self.bound) != self.candidate_token):
            raise RuntimeError("No confirmed Bluetooth target.")
        await self.radio.keyboard.send_to(self.bound, rid, report)

    def stop(self):
        self.radio.close(self)


class Controls:
    def __init__(self, screen, ws, make_device, notice, radio):
        self.screen, self.ws, self.make_device = screen, ws, make_device
        self.notice = notice
        self.radio = radio
        self.offered = None
        self.ready = asyncio.Event()
        self.lock = asyncio.Lock()
        self.device = self.live = self.monitor = None
        self.state = self.grant = self.size = None
        self.last_input = 0

    async def __aenter__(self):
        if self.make_device:
            self.monitor = asyncio.create_task(self.run())
        return self

    async def __aexit__(self, *args):
        if self.monitor:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)
        await self.disarm()
        if self.device:
            with contextlib.suppress(Exception):
                self.device.stop()

    async def disarm(self):
        self.ready.clear()
        if self.grant:
            self.grant = self.size = None
            self.notice("Input released.")
        if self.live:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.live.release(), 1)

    def status(self):
        if not self.live:
            return self.state or "starting"
        try:
            problem = self.device.refresh()
            if problem:
                return problem
            if not connected(self.device):
                return "waiting"
            if not self.live.phone.touch.subscribed():
                return "touch"
        except Exception:
            return "changed"
        if not self.screen.usable():
            return "video"
        frame = self.screen.frame
        return "ready" if frame.width < frame.height else "portrait"

    def dimensions(self):
        frame = self.screen.frame
        return (frame.width, frame.height) if frame else None

    async def update(self, state):
        if state != self.state:
            if state == "ready":
                self.notice("Bluetooth touch and video ready.")
            elif state in ("waiting", "unavailable", "touch", "changed"):
                self.notice("Bluetooth " + state + ".")
        self.state = state
        self.offered = self.device.offer if self.device and state == "ready" else None
        if not self.ws.closed:
            await self.ws.send_json({"control": state, "grant": self.grant, "offer": self.offered,
                                     "targets": self.targets(), "devices": self.radio.directory.public()})

    def targets(self):
        if self.device:
            with contextlib.suppress(Exception):
                return self.device.choices()
        return []

    async def run(self):
        try:
            self.device = await self.radio.open(self.make_device, self.screen.slot)
            self.live = LiveSession(Phone(self.device, self.screen), self.ready, lambda: False)
        except Exception:
            await self.update("unavailable")
            return
        while not self.ws.closed and not self.screen.ended.is_set():
            async with self.lock:
                if self.screen.ended.is_set():
                    return
                status = self.status()
                expired = self.live.busy and time.monotonic() - self.last_input > 5
                if (status != self.state or expired or (status == "ready" and self.device.offer != self.offered) or
                        (self.grant and self.size != self.dimensions())):
                    await self.disarm()
                    await self.update(status)
            await asyncio.sleep(.2)

    async def press_home(self):
        if self.live.busy:
            raise ValueError("Cannot press Home during a touch.")
        # Older pairings may have subscribed only to keyboard and touch.
        # Choose once: retrying an uncertain press could open the app switcher.
        if self.device.active_id not in self.device.clients().get(HOME, {}):
            await self.live.phone.op("nav.home")  # Command+H
            return
        try:
            await self.device.send(HOME, b"\x01")
            await asyncio.sleep(.06)
        finally:
            await self.device.send(HOME, b"\x00")

    async def handle(self, event, displayed):
        # Each activation is scoped to this stream, this size and the original
        # BLE peer. No buffered input survives a release or a new connection.
        kind = event.get("type")
        if kind == "targets":
            if self.device:
                await self.radio.resolve_names()
            await self.ws.send_json({"targets": self.targets()})
            return
        async with self.lock:
            status = self.status()
            if kind in ("target", "unbind"):
                if kind == "target" and self.grant:
                    return
                await self.disarm()
                token = event.get("value") if kind == "target" else None
                if self.device:
                    try:
                        if (kind == "target" and not token) or not self.device.choose(token):
                            await self.ws.send_json({"targetError": "That phone is no longer available."})
                    except Exception:
                        await self.ws.send_json({"targetError": "Reconnect Bluetooth and try again."})
                await self.update(self.status())
                return
            if kind == "release":
                await self.disarm()
                await self.update(status)
                return
            if kind == "enable":
                await self.disarm()
                confirmed = False
                try:
                    if (displayed and status == "ready" and self.state == "ready"
                            and (event.get("width"), event.get("height")) == self.dimensions()):
                        confirmed = self.device.confirm(event.get("offer"))
                except (ValueError, OSError, RuntimeError):
                    await self.ws.send_json({"targetError": "Couldn't confirm this phone. Check Devices and retry."})
                if confirmed:
                    self.size = self.dimensions()
                    self.grant = secrets.token_hex(12)
                    self.ready.set()
                    self.notice("Input enabled.")
                await self.update(status)
                return
            if not self.grant or event.get("grant") != self.grant:
                return
            if not displayed or status != "ready" or self.size != self.dimensions():
                await self.disarm()
                await self.update(status)
                return
            try:
                action = self.press_home() if kind == "home" else self.live.input(event)
                await asyncio.wait_for(action, 2)
            except Exception:
                await self.disarm()
                await self.update(self.status())
                return
            self.last_input = time.monotonic()
            await self.ws.send_json({"ack": self.grant})
