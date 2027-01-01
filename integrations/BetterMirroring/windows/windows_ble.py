"""Publish a local HID service using the Windows Bluetooth LE peripheral API."""
import asyncio
from uuid import UUID

from winrt.windows.devices.bluetooth import BluetoothAdapter, BluetoothError
from winrt.windows.devices.enumeration import DeviceInformation
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicProperties as Prop, GattCommunicationStatus,
    GattLocalCharacteristicParameters, GattLocalDescriptorParameters,
    GattProtectionLevel, GattServiceProvider, GattServiceProviderAdvertisingParameters,
    GattServiceProviderAdvertisementStatus as Ad, GattSessionStatus, GattWriteOption,
)
from winrt.windows.devices.radios import RadioState

from reports import MAP, KEYBOARD, POINTER, INPUT, OUTPUT, IDLE, HOME, HOME_MAP
from digitizer import TOUCH, TOUCH_MAP, FEATURE, MAX_CONTACTS, EMPTY

SECURE = GattProtectionLevel.ENCRYPTION_REQUIRED


def uuid(code):
    return UUID(f"0000{code:04x}-0000-1000-8000-00805f9b34fb")


def require(result, code):
    if result.error != BluetoothError.SUCCESS:
        raise RuntimeError(f"Bluetooth service or attribute {code:04X}: {result.error.name}")
    return result


async def adapter_check():
    adapter = await BluetoothAdapter.get_default_async()
    if not adapter or not adapter.is_peripheral_role_supported:
        raise RuntimeError("This adapter cannot advertise Bluetooth LE accessories.")
    if (await adapter.get_radio_async()).state != RadioState.ON:
        raise RuntimeError("Turn on Bluetooth in Windows Settings.")


class Keyboard:
    def __init__(self, *, touch=False, home=False):
        self.touch = touch
        self.home = home
        self.provider = None
        self.handlers = []
        self.inputs = {}
        self.active_id = None
        self.writes = 0

    def handle_write(self, sender, event):
        # Windows invokes event handlers on its own threads.
        deferral = event.get_deferral()

        async def respond():
            try:
                request = await event.get_request_async()
                if request:
                    self.writes += 1
                    if request.option == GattWriteOption.WRITE_WITH_RESPONSE:
                        request.respond()
            except OSError:
                pass  # A disconnect can cancel an outstanding write.
            finally:
                deferral.complete()

        if self.loop.is_closed():
            deferral.complete()
        else:
            asyncio.run_coroutine_threadsafe(respond(), self.loop)

    async def characteristic(self, code, flags, value=None, ref=None):
        params = GattLocalCharacteristicParameters()
        params.characteristic_properties = flags
        if flags & Prop.READ:
            params.read_protection_level = SECURE
        if flags & (Prop.WRITE | Prop.WRITE_WITHOUT_RESPONSE):
            params.write_protection_level = SECURE
        if value is not None:
            params.static_value = value
        result = await self.provider.service.create_characteristic_async(uuid(code), params)
        char = require(result, code).characteristic
        if flags & (Prop.WRITE | Prop.WRITE_WITHOUT_RESPONSE):
            self.handlers.append((char, char.add_write_requested(self.handle_write)))
        if ref:
            desc = GattLocalDescriptorParameters()
            desc.static_value = bytes(ref)
            desc.read_protection_level = SECURE
            require(await char.create_descriptor_async(uuid(0x2908), desc), 0x2908)
            if ref[1] == INPUT:
                self.inputs[ref[0]] = char

    async def create(self):
        await adapter_check()
        self.loop = asyncio.get_running_loop()
        result = await GattServiceProvider.create_async(uuid(0x1812))
        self.provider = require(result, 0x1812).service_provider
        await self.characteristic(0x2a4a, Prop.READ, bytes([0x11, 0x01, 0, 2]))
        report_map = MAP + (TOUCH_MAP if self.touch else b"") + (HOME_MAP if self.home else b"")
        await self.characteristic(0x2a4b, Prop.READ, report_map)
        await self.characteristic(0x2a4c, Prop.WRITE_WITHOUT_RESPONSE)
        await self.characteristic(0x2a4d, Prop.READ | Prop.NOTIFY, IDLE, (KEYBOARD, INPUT))
        await self.characteristic(0x2a4d, Prop.READ | Prop.WRITE | Prop.WRITE_WITHOUT_RESPONSE,
                                  bytes(1), (KEYBOARD, OUTPUT))
        await self.characteristic(0x2a4d, Prop.READ | Prop.NOTIFY, bytes(4), (POINTER, INPUT))
        if self.touch:
            await self.characteristic(0x2a4d, Prop.READ | Prop.NOTIFY, EMPTY, (TOUCH, INPUT))
            await self.characteristic(0x2a4d, Prop.READ, bytes([MAX_CONTACTS]), (TOUCH, FEATURE))
        if self.home:
            await self.characteristic(0x2a4d, Prop.READ | Prop.NOTIFY, bytes(1), (HOME, INPUT))

    async def advertise(self):
        params = GattServiceProviderAdvertisingParameters()
        params.is_connectable = True
        params.is_discoverable = True
        self.provider.start_advertising_with_parameters(params)
        for _ in range(50):
            await asyncio.sleep(.1)
            if self.provider.advertisement_status in (Ad.STARTED, Ad.STARTED_WITHOUT_ALL_ADVERTISEMENT_DATA):
                return self.provider.advertisement_status.name
            if self.provider.advertisement_status == Ad.ABORTED:
                break
        raise RuntimeError("Advertising failed: " + self.provider.advertisement_status.name)

    def clients(self):
        result = {}
        for rid, char in self.inputs.items():
            peers = result[rid] = {}
            for client in char.subscribed_clients:
                session = client.session
                if session.session_status != GattSessionStatus.ACTIVE:
                    continue
                peer = session.device_id.id
                if not peer or peer in peers:
                    raise RuntimeError("Cannot distinguish Bluetooth targets.")
                peers[peer] = client
        return result

    async def send(self, rid, data):
        peers = self.clients()
        ids = set().union(*peers.values())
        if ids != {self.active_id} or self.active_id not in peers[rid]:
            raise RuntimeError("Connection changed. No more input will be sent.")
        await self._notify(rid, data, peers[rid][self.active_id])

    async def send_to(self, peer, rid, data):
        # Resolve the exact subscription again for each report, including
        # key-up and touch release. Never fall back to a broadcast.
        client = self.clients().get(rid, {}).get(peer)
        if client is None:
            raise RuntimeError("This iPhone is no longer subscribed.")
        await self._notify(rid, data, client)

    @staticmethod
    async def device_name(peer):
        # Resolve only an existing subscription, without scanning or pairing.
        info = await DeviceInformation.create_from_id_async(peer)
        return info.name if info else ""

    async def _notify(self, rid, data, client):
        result = await self.inputs[rid].notify_value_async(data, client)
        if result.status != GattCommunicationStatus.SUCCESS:
            raise RuntimeError(f"Bluetooth delivery failed: {result.status.name}")

    def stop(self):
        if self.provider:
            if self.provider.advertisement_status in (Ad.STARTED, Ad.STARTED_WITHOUT_ALL_ADVERTISEMENT_DATA):
                self.provider.stop_advertising()
            for char, token in self.handlers:
                char.remove_write_requested(token)
            self.handlers.clear()
            self.inputs.clear()
            self.provider = None
