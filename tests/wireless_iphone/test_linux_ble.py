"""Exercise the real Linux GATT application over a private Unix test bus."""
import asyncio
from importlib.util import find_spec
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest

if sys.platform != "linux" or find_spec("dbus_fast") is None:
    raise unittest.SkipTest("requires Unix D-Bus file descriptors")

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

import linux_ble as ble
from digitizer import TOUCH, TOUCH_MAP, EMPTY, MAX_CONTACTS
from reports import HOME, KEYBOARD, MAP, HOME_MAP, IDLE, connected, key_report

HCI = "/org/bluez/hci0"
PHONE = HCI + "/dev_11_22_33_44_55_66"


def interfaces(powered=True, slots=1, role="peripheral"):
    return {"org.bluez.Adapter1": {"Powered": Variant("b", powered), "Roles": Variant("as", [role])},
            ble.ADV: {"SupportedInstances": Variant("y", slots)}, ble.GATT: {}}


class AdapterTests(unittest.TestCase):
    def test_advertisement_fits_the_scan_response(self):
        from unittest.mock import patch
        with patch("linux_ble.socket.gethostname", return_value="pi-" + "é" * 30 + ".local"):
            name = ble.Keyboard(None, None, HCI).ad["LocalName"].value
            self.assertEqual(name, "Phone Harness pi-" + "é" * 5)

    def test_adapter_capabilities(self):
        for props, error in (({}, "No Bluetooth"), (interfaces(False), "Turn on"),
                             (interfaces(slots=0), "slot"), (interfaces(role="central"), "peripheral")):
            with self.assertRaisesRegex(RuntimeError, error):
                ble.select_adapter({HCI: props})
        self.assertEqual(ble.select_adapter({HCI: interfaces(False), HCI+"1": interfaces()}), HCI+"1")


@unittest.skipUnless(shutil.which("dbus-daemon"), "requires private dbus-daemon fixture")
class BlueZFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # An isolated bus with no system Bluetooth or network access. Do not
        # inherit a desktop session bus or attempt to start a Bluetooth daemon.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.process = await asyncio.create_subprocess_exec(
            "dbus-daemon", "--session", "--nofork", "--nopidfile", "--print-address=1",
            "--address=unix:path=" + str(Path(tmp.name) / "bus"), stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.shutdown)
        self.address = (await self.process.stdout.readline()).decode().strip()
        self.assertTrue(self.address.startswith("unix:path=" + tmp.name))
        self.bus = await MessageBus(bus_address=self.address, negotiate_unix_fd=True).connect()
        self.addAsyncCleanup(self.disconnect, self.bus)
        await self.bus.request_name("org.bluez")
        self.bus.add_message_handler(self.bluez)
        self.calls = []
        self.paired = True
        self.fail_registration = False

    async def shutdown(self):
        self.process.terminate()
        await self.process.wait()

    async def disconnect(self, bus):
        bus.disconnect()
        await bus.wait_for_disconnect()

    def bluez(self, msg):
        if msg.message_type != MessageType.METHOD_CALL:
            return
        self.calls.append(msg.member)
        reply = Message.new_method_return
        if msg.interface == ble.OBJECTS and msg.path == "/":
            return reply(msg, "a{oa{sa{sv}}}", [{HCI: interfaces()}])
        if msg.path == HCI and msg.interface in (ble.GATT, ble.ADV):
            if self.fail_registration and msg.member == "RegisterAdvertisement":
                return Message.new_error(msg, "org.bluez.Error.Failed", "No slot")
            return reply(msg)
        if msg.path == PHONE and msg.member == "GetAll" and msg.body == ["org.bluez.Device1"]:
            return reply(msg, "a{sv}", [{"Connected": Variant("b", True),
                                         "Paired": Variant("b", self.paired)}])

    async def request(self, path, interface, member, signature="", body=None, *, bus=None):
        request = Message(destination=self.device.bus.unique_name, path=path, interface=interface,
                          member=member, signature=signature, body=body or [])
        return await asyncio.wait_for((bus or self.bus).call(request), timeout=2)

    async def start(self):
        self.device = await self.enterAsyncContext(ble.adapter(address=self.address))
        self.assertEqual(self.calls, ["GetManagedObjects"])
        await self.device.start()
        self.assertEqual(self.calls[1:], ["RegisterApplication", "RegisterAdvertisement"])

    async def subscribe(self, rid, peer=PHONE, *, bus=None, error=None):
        props = {"device": Variant("o", peer), "link": Variant("s", "LE"), "mtu": Variant("q", 128)}
        reply = await self.request(f"{ble.SERVICE}/in{rid}", ble.CHAR, "AcquireNotify",
                                   "a{sv}", [props], bus=bus)
        if error:
            self.assertEqual(reply.error_name, error)
            self.assertFalse(reply.unix_fds)
            return
        self.assertEqual(reply.signature, "hq", reply.body)
        self.assertEqual(reply.body, [0, 128])
        channel = socket.socket(fileno=reply.unix_fds[0])
        channel.settimeout(.5)
        self.addCleanup(channel.close)
        return channel


class BlueZTests(BlueZFixture):
    async def test_encrypted_service_and_advertisement(self):
        await self.start()
        response = await self.request(ble.APP, ble.OBJECTS, "GetManagedObjects")
        objects, = response.body
        self.assertEqual(len(objects), 16)
        for path, rid in self.device.inputs.items():
            props = objects[path][ble.CHAR]
            self.assertIn("encrypt-read", props["Flags"].value)
            self.assertIn("encrypt-notify", props["Flags"].value)
            ref = await self.request(path+"/ref", ble.DESC, "ReadValue", "a{sv}", [{}])
            self.assertEqual(ref.body, [bytes((rid, 1))])
        read = await self.request(ble.SERVICE+"/map", ble.CHAR, "ReadValue", "a{sv}",
                                  [{"offset": Variant("q", 22)}])
        self.assertEqual(read.body, [(MAP + TOUCH_MAP + HOME_MAP)[22:]])
        read = await self.request(ble.SERVICE+"/contacts", ble.CHAR, "ReadValue", "a{sv}", [{}])
        self.assertEqual(read.body, [bytes([MAX_CONTACTS])])
        write = await self.request(ble.SERVICE+"/led", ble.CHAR, "WriteValue", "aya{sv}", [b"\x02", {}])
        self.assertEqual(write.message_type, MessageType.METHOD_RETURN)
        ad, = (await self.request(ble.AD, ble.PROPS, "GetAll", "s", [ble.ADVERTISEMENT])).body
        self.assertEqual(ad["Type"].value, "peripheral")
        self.assertEqual(ad["ServiceUUIDs"].value, [ble.uuid(0x1812)])

    async def test_paired_reports_and_disconnect(self):
        await self.start()
        self.paired = False
        keyboard = await self.subscribe(KEYBOARD)
        touch = await self.subscribe(TOUCH)
        home = await self.subscribe(HOME)
        self.assertFalse(connected(self.device))
        with self.assertRaises(RuntimeError):
            await self.device.send(KEYBOARD, IDLE)
        self.paired = True
        await asyncio.wait_for(self.device.check, timeout=2)
        self.assertTrue(connected(self.device))
        self.assertEqual(self.calls.count("UnregisterAdvertisement"), 1)
        with self.assertRaises(RuntimeError):
            await self.device.send_to(self.device.peer + "_other", KEYBOARD, IDLE)
        with self.assertRaises(RuntimeError):
            await self.device.send_to(self.device.peer, KEYBOARD, b"")
        for channel, rid, data in ((keyboard, KEYBOARD, key_report("a")), (keyboard, KEYBOARD, IDLE),
                                   (touch, TOUCH, EMPTY), (home, HOME, b"\x01"), (home, HOME, b"\x00")):
            await self.device.send(rid, data)
            self.assertEqual(channel.recv(64), data)
        touch.close()
        async with asyncio.timeout(1):
            while not self.device.error:
                await asyncio.sleep(.01)
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            await self.device.send(KEYBOARD, IDLE)

    async def test_second_phone_and_untrusted_bus_sender(self):
        await self.start()
        stranger = await MessageBus(bus_address=self.address, negotiate_unix_fd=True).connect()
        self.addAsyncCleanup(self.disconnect, stranger)
        await self.subscribe(KEYBOARD, bus=stranger, error="org.freedesktop.DBus.Error.AccessDenied")
        self.assertIsNone(self.device.peer)
        await self.subscribe(KEYBOARD)
        await self.device.check
        self.assertTrue(connected(self.device))
        await self.subscribe(TOUCH, peer=PHONE+"1", error="org.bluez.Error.NotPermitted")
        with self.assertRaisesRegex(RuntimeError, "only one"):
            await self.device.send(KEYBOARD, IDLE)

    async def test_no_anonymous_fallback(self):
        await self.start()
        reply = await self.request(ble.SERVICE+"/in1", ble.CHAR, "StartNotify")
        self.assertEqual(reply.error_name, "org.bluez.Error.NotSupported")
        with self.assertRaisesRegex(RuntimeError, "AcquireNotify"):
            connected(self.device)

    async def test_registration_is_revoked_when_session_ends(self):
        async with ble.adapter(address=self.address) as device:
            await device.start()
            self.assertTrue(device.advertising)
        self.assertEqual(self.calls[-2:], ["UnregisterAdvertisement", "UnregisterApplication"])
        self.assertFalse(device.bus.connected)

    async def test_partial_registration_cleanup(self):
        self.fail_registration = True
        with self.assertRaisesRegex(RuntimeError, "RegisterAdvertisement"):
            async with ble.adapter(address=self.address) as device:
                await device.start()
        self.assertEqual(self.calls[-1], "UnregisterApplication")
        self.assertFalse(device.bus.connected)
