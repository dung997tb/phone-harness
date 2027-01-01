"""BlueZ LE peripheral for one encrypted iPhone HID connection.

Use BlueZ's per-device AcquireNotify sockets. Never broadcast Value changes
or fall back to StartNotify, which has no device identity. The desktop owns
pairing. No global BlueZ settings, default agent or adapter alias are changed.
"""
import asyncio
from contextlib import asynccontextmanager, suppress
import socket

from dbus_fast import BusType, Message, MessageFlag, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusFastError

from digitizer import EMPTY, FEATURE, MAX_CONTACTS, TOUCH, TOUCH_MAP
from reports import HOME, HOME_MAP, IDLE, INPUT, KEYBOARD, MAP, OUTPUT, POINTER

APP = "/org/phoneharness/iphone"
AD = "/org/phoneharness/advertisement"
SERVICE = APP + "/hid"
GATT = "org.bluez.GattManager1"
ADV = "org.bluez.LEAdvertisingManager1"
ADVERTISEMENT = "org.bluez.LEAdvertisement1"
CHAR = "org.bluez.GattCharacteristic1"
DESC = "org.bluez.GattDescriptor1"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
PROPS = "org.freedesktop.DBus.Properties"
INITIAL = {KEYBOARD: IDLE, POINTER: bytes(4), TOUCH: EMPTY, HOME: bytes(1)}


def local_name():
    # The local name goes in a legacy scan response. Never split a UTF-8 character.
    host = socket.gethostname().split(".")[0]
    return ("Phone Harness " + host).encode()[:28].decode(errors="ignore")


def uuid(code):
    return f"0000{code:04x}-0000-1000-8000-00805f9b34fb"


def value(props, name, default=None):
    return props[name].value if name in props else default


def select_adapter(objects):
    reason = "No Bluetooth adapter. Use a Linux Bluetooth LE peripheral adapter."
    for path, interfaces in objects.items():
        if "org.bluez.Adapter1" not in interfaces:
            continue
        adapter = interfaces["org.bluez.Adapter1"]
        if not value(adapter, "Powered"):
            reason = "Turn on Bluetooth in Linux Settings."
            continue
        roles = value(adapter, "Roles")
        if GATT not in interfaces or ADV not in interfaces or (
                roles and not {"peripheral", "central-peripheral"}.intersection(roles)):
            reason = "This adapter lacks BlueZ GATT or LE peripheral support."
            continue
        if not value(interfaces[ADV], "SupportedInstances", 1):
            reason = "No Bluetooth advertising slot is free."
            continue
        return path
    raise RuntimeError(reason)


async def call(bus, dest, path, interface, member, signature="", body=None):
    request = Message(destination=dest, path=path, interface=interface, member=member,
                      signature=signature, body=body or [], flags=MessageFlag.NO_AUTOSTART)
    try:
        reply = await asyncio.wait_for(bus.call(request), timeout=8)
    except TimeoutError:
        raise RuntimeError(f"BlueZ timed out during {member}.") from None
    except (DBusFastError, OSError, EOFError) as exc:
        raise RuntimeError(f"Lost the BlueZ connection during {member}.") from exc
    if reply.message_type == MessageType.ERROR:
        if member == "GetNameOwner":
            raise RuntimeError("BlueZ is not running on the Linux system bus.")
        raise RuntimeError(f"BlueZ {member} failed ({reply.error_name}).")
    return reply.body


@asynccontextmanager
async def adapter(*, address=None):
    """Read-only until start(). Tests supply a private bus address."""
    try:
        bus = await MessageBus(bus_address=address, bus_type=BusType.SYSTEM,
                               negotiate_unix_fd=True).connect()
    except (DBusFastError, OSError, EOFError) as exc:
        raise RuntimeError("Cannot reach the Linux system bus. Use a desktop with BlueZ.") from exc
    try:
        owner, = await call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                            "org.freedesktop.DBus", "GetNameOwner", "s", ["org.bluez"])
        objects, = await call(bus, owner, "/", OBJECTS, "GetManagedObjects")
        device = Keyboard(bus, owner, select_adapter(objects))
        bus.add_message_handler(device.handle)
        try:
            yield device
        finally:
            await device.close()
            bus.remove_message_handler(device.handle)
    finally:
        if bus.connected:
            bus.disconnect()
        with suppress(OSError, EOFError):
            await bus.wait_for_disconnect()


class Keyboard:
    touch = True

    def __init__(self, bus, owner, path):
        self.bus, self.owner, self.path = bus, owner, path
        self.name = local_name()
        self.active_id = self.peer = self.error = self.check = None
        self.verified = self.registered = self.advertising = False
        self.channels = {}
        self.objects = {SERVICE: {"org.bluez.GattService1": {
            "UUID": Variant("s", uuid(0x1812)), "Primary": Variant("b", True)}}}
        self.ad = {
            "Type": Variant("s", "peripheral"), "LocalName": Variant("s", self.name),
            "ServiceUUIDs": Variant("as", [uuid(0x1812)]), "Appearance": Variant("q", 0x03C1),
            "Discoverable": Variant("b", True),
        }
        self.values, self.inputs = {}, {}
        self.add("info", 0x2A4A, bytes([0x11, 1, 0, 2]))
        self.add("map", 0x2A4B, MAP + TOUCH_MAP + HOME_MAP)
        self.add("control", 0x2A4C, None, writable=True)
        for rid, initial in INITIAL.items():
            self.add(f"in{rid}", 0x2A4D, initial, (rid, INPUT))
        self.add("led", 0x2A4D, bytes(1), (KEYBOARD, OUTPUT), writable=True)
        self.add("contacts", 0x2A4D, bytes([MAX_CONTACTS]), (TOUCH, FEATURE))

    def add(self, name, code, initial, ref=None, *, writable=False):
        path = SERVICE + "/" + name
        flags = []
        props = {"UUID": Variant("s", uuid(code)), "Service": Variant("o", SERVICE)}
        if initial is not None:
            flags.append("encrypt-read")
            self.values[path] = initial
        if writable:
            flags.extend(["encrypt-write", "write-without-response"])
        if ref:
            self.objects[path + "/ref"] = {DESC: {
                "UUID": Variant("s", uuid(0x2908)), "Characteristic": Variant("o", path),
                "Flags": Variant("as", ["encrypt-read"])}}
            self.values[path + "/ref"] = bytes(ref)
            if ref[1] == INPUT:
                self.inputs[path] = ref[0]
                flags.extend(["notify", "encrypt-notify"])
                props["NotifyAcquired"] = Variant("b", False)
        props["Flags"] = Variant("as", flags)
        self.objects[path] = {CHAR: props}

    async def start(self):
        await self.create()
        await self.advertise()

    async def register(self, interface, method, path):
        try:
            await call(self.bus, self.owner, self.path, interface, method, "oa{sv}", [path, {}])
        except (RuntimeError, OSError):
            # A preview can keep streaming after control setup fails. Drop the
            # dedicated connection now, including any timed-out registration.
            await self.close()
            if self.bus.connected:
                self.bus.disconnect()
            raise

    async def create(self):
        await self.register(GATT, "RegisterApplication", APP)
        self.registered = True

    async def advertise(self):
        await self.register(ADV, "RegisterAdvertisement", AD)
        self.advertising = True
        if self.verified:
            await self.hide()
        print(f"In iPhone Settings > Bluetooth, select {self.name}. "
              "Confirm matching codes in Linux Bluetooth settings if asked.", flush=True)

    async def hide(self):
        if self.advertising:
            await call(self.bus, self.owner, self.path, ADV, "UnregisterAdvertisement", "o", [AD])
            self.advertising = False

    def stop(self):
        """Revoke input immediately. The adapter context owns asynchronous cleanup."""
        self.error = "Bluetooth stopped."
        if self.check:
            self.check.cancel()
        for rid in list(self.channels):
            self.drop(rid)

    async def close(self):
        self.stop()
        if self.check:
            await asyncio.gather(self.check, return_exceptions=True)
        # Closing this dedicated bus connection also revokes both registrations.
        if self.bus.connected:
            with suppress(RuntimeError, OSError, EOFError):
                await self.hide()
            if self.registered:
                with suppress(RuntimeError, OSError, EOFError):
                    await call(self.bus, self.owner, self.path, GATT, "UnregisterApplication", "o", [APP])
                self.registered = False

    async def verify(self):
        try:
            # A subscription can arrive just before the desktop finishes pairing.
            for _ in range(40):
                props, = await call(self.bus, self.owner, self.peer, PROPS, "GetAll", "s",
                                    ["org.bluez.Device1"])
                if value(props, "Paired") and value(props, "Connected"):
                    await self.hide()
                    self.verified = True
                    return
                await asyncio.sleep(.25)
            self.error = "Finish pairing in Linux Bluetooth settings, then reconnect."
        except (RuntimeError, OSError, EOFError):
            self.error = "Could not verify the paired Bluetooth connection."

    def handle(self, msg):
        if msg.message_type != MessageType.METHOD_CALL:
            return
        if msg.sender != self.owner:
            return Message.new_error(msg, "org.freedesktop.DBus.Error.AccessDenied", "BlueZ only.")
        reply = Message.new_method_return
        if msg.path == APP and msg.interface == OBJECTS and msg.member == "GetManagedObjects":
            return reply(msg, "a{oa{sa{sv}}}", [self.objects])
        if msg.path == AD and msg.interface == ADVERTISEMENT and msg.member == "Release":
            self.advertising = False
            return reply(msg)
        interfaces = {ADVERTISEMENT: self.ad} if msg.path == AD else self.objects.get(msg.path, {})
        if msg.interface == PROPS and msg.body and msg.body[0] in interfaces:
            props = interfaces[msg.body[0]]
            if msg.member == "GetAll":
                return reply(msg, "a{sv}", [props])
            if msg.member == "Get" and msg.body[1] in props:
                return reply(msg, "v", [props[msg.body[1]]])
        if msg.interface not in (CHAR, DESC) or msg.interface not in interfaces:
            return
        if msg.member == "ReadValue" and msg.path in self.values:
            offset = value(msg.body[0], "offset", 0)
            data = self.values[msg.path]
            if offset > len(data):
                return Message.new_error(msg, "org.bluez.Error.InvalidOffset", "Invalid offset.")
            return reply(msg, "ay", [data[offset:]])
        if msg.member == "WriteValue" and msg.path in (SERVICE + "/led", SERVICE + "/control"):
            data, options = msg.body
            if len(data) != 1 or value(options, "offset", 0):
                return Message.new_error(msg, "org.bluez.Error.InvalidValueLength", "Expected one byte.")
            if msg.path in self.values:
                self.values[msg.path] = data
            return reply(msg)
        if msg.path in self.inputs:
            if msg.member == "AcquireNotify":
                return self.acquire(msg, self.inputs[msg.path])
            if msg.member == "StartNotify":
                self.error = "BlueZ must support per-device AcquireNotify."
            if msg.member == "StopNotify":
                self.drop(self.inputs[msg.path])
                return reply(msg)
        return Message.new_error(msg, "org.bluez.Error.NotSupported", "Unsupported operation.")

    def acquire(self, msg, rid):
        # Some BlueZ versions fan notifications out to all subscribed clients.
        # A second peer must invalidate this entire session, even across report IDs.
        options, = msg.body
        peer = value(options, "device", "")
        mtu = value(options, "mtu", 0)
        if (not peer.startswith(self.path + "/dev_") or value(options, "link") != "LE"
                or mtu < 23 or self.peer not in (None, peer) or rid in self.channels):
            self.error = "Bluetooth client changed or unsupported. Connect only one iPhone."
        if self.error:
            return Message.new_error(msg, "org.bluez.Error.NotPermitted", self.error)
        self.peer = peer
        if self.check is None:
            self.check = asyncio.create_task(self.verify())
        local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        local.setblocking(False)
        self.channels[rid] = local
        asyncio.get_running_loop().add_reader(local, self.drop, rid)
        self.objects[msg.path][CHAR]["NotifyAcquired"] = Variant("b", True)
        # The returned fd is an index. Keep the peer fd open until sendmsg completes.
        reply = Message.new_method_return(msg, "hq", [0, mtu], unix_fds=[remote.fileno()])
        self.bus.send(reply).add_done_callback(lambda _: remote.close())
        return True

    def drop(self, rid):
        channel = self.channels.pop(rid, None)
        if channel:
            self.objects[f"{SERVICE}/in{rid}"][CHAR]["NotifyAcquired"] = Variant("b", False)
            asyncio.get_running_loop().remove_reader(channel)
            channel.close()
            if not self.error and rid in (KEYBOARD, TOUCH):
                self.error = "Bluetooth keyboard or touch disconnected."

    def clients(self):
        if self.error or not self.bus.connected:
            raise RuntimeError(self.error or "Linux system bus disconnected.")
        return {rid: {self.peer: self.channels[rid]} if self.verified and rid in self.channels else {}
                for rid in INITIAL}

    async def send(self, rid, data):
        await self.send_to(self.active_id, rid, data)

    async def send_to(self, peer, rid, data):
        # The preview binds its own confirmed peer. The CLI uses active_id.
        # Both must still own this exact verified LE subscription.
        channel = self.clients().get(rid, {}).get(peer)
        if not channel or len(data) != len(INITIAL[rid]):
            raise RuntimeError("Check Bluetooth report and iPhone connection.")
        try:
            if channel.send(data) != len(data):
                raise OSError("Short Bluetooth write")
        except OSError as exc:
            self.error = "Bluetooth delivery failed. Reconnect the iPhone."
            raise RuntimeError(self.error) from exc
