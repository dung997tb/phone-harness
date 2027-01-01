"""A keyboard and one-finger digitizer. All CoreBluetooth calls run on the main queue."""
from collections import deque
import time

import CoreBluetooth as CB
from Foundation import NSObject
import objc

from digitizer import EMPTY, FEATURE, MAX_CONTACTS, TOUCH, TOUCH_MAP
from existing import ExistingLink
from reports import IDLE, INPUT, KEYBOARD, MAP, OUTPUT, POINTER

LOCAL_NAME = "PH Keys"
uuid = CB.CBUUID.UUIDWithString_
READ = CB.CBCharacteristicPropertyRead
WRITE = CB.CBCharacteristicPropertyWriteWithoutResponse
NOTIFY = CB.CBCharacteristicPropertyNotify | CB.CBCharacteristicPropertyNotifyEncryptionRequired
SECURE = CB.CBAttributePermissionsReadEncryptionRequired
WRITABLE = CB.CBAttributePermissionsWriteEncryptionRequired


def device_info():
    service = CB.CBMutableService.alloc().initWithType_primary_(
        uuid("0000180A-0000-1000-8000-00805F9B34FB"), True)
    service.setCharacteristics_([
        CB.CBMutableCharacteristic.alloc().initWithType_properties_value_permissions_(
            uuid(code), READ, value, CB.CBAttributePermissionsReadable)
        for code, value in (("2A29", b"Phone Harness"), ("2A24", b"BetterMirroring"),
                            ("2A50", bytes([2, 255, 255, 1, 0, 0, 1])))])
    return service


def hid_service():
    # Use the full Bluetooth Base UUID for the service, short IDs on the air.
    service = CB.CBMutableService.alloc().initWithType_primary_(
        uuid("00001812-0000-1000-8000-00805F9B34FB"), True)
    chars, values, inputs = [], {}, {}

    def add(code, props, perms, value, ref=None):
        # Supply even constant values through the encrypted read callback.
        char = CB.CBMutableCharacteristic.alloc().initWithType_properties_value_permissions_(
            uuid(code), props, None, perms)
        if ref:
            char.setDescriptors_([CB.CBMutableDescriptor.alloc().initWithType_value_(
                uuid("2908"), bytes(ref))])
            if ref[1] == INPUT:
                inputs[ref[0]] = char
        chars.append(char)
        if value is not None:
            values[char] = value

    add("2A4A", READ, SECURE, bytes((0x11, 1, 0, 2)))
    add("2A4B", READ, SECURE, MAP + TOUCH_MAP)
    add("2A4C", WRITE, WRITABLE, None)
    for kind, value in ((KEYBOARD, IDLE), (POINTER, bytes(4)), (TOUCH, EMPTY)):
        add("2A4D", READ | NOTIFY, SECURE, value, (kind, INPUT))
    add("2A4D", READ | WRITE | CB.CBCharacteristicPropertyWrite, SECURE | WRITABLE,
        bytes(1), (KEYBOARD, OUTPUT))
    add("2A4D", READ, SECURE, bytes([MAX_CONTACTS]), (TOUCH, FEATURE))
    service.setCharacteristics_(chars)
    return service, values, inputs


class Peripheral(NSObject, protocols=[objc.protocolNamed("CBPeripheralManagerDelegate")]):
    link = publisher = routes = None
    enrolling = None
    pairing = False
    pairing_filter = None

    @objc.python_method
    def start(self, existing=False, reserved=None, sharing=None):
        self.error = None
        self.status = "Starting Bluetooth…"
        self.peer = None
        self.kinds = set()
        self.pending = deque()
        self.skip_key = self.typing_warning = False
        self.sent = {KEYBOARD: 0, TOUCH: 0}
        # Only keep the stages reached during this attempt. No device IDs,
        # key data or request bodies are needed to explain a stalled setup.
        self.accessed = self.map_requested = False
        self.link = reserved if reserved is not None else ExistingLink.new() if existing else None
        self.pairing = self.link is None
        self.ignored_subscriber = False
        self.published = False
        self.next_check = 0
        if sharing is not None:
            self.join(sharing)
            return
        self.manager = CB.CBPeripheralManager.alloc().initWithDelegate_queue_(self, None)

    @objc.python_method
    def join(self, sharing):
        """Share one published service. Each route owns a separate peer and queue."""
        self.manager = None
        if not sharing.ready() or not sharing.peer:
            self.stop("Finish or cancel Bluetooth setup in the other tab first. Video can stay on.")
            return
        publisher = sharing.publisher or sharing
        if publisher.enrolling or (publisher.routes and any(not r.ready() for r in publisher.routes.values())):
            self.stop("Finish or cancel the other Bluetooth setup first.")
            return
        if self.pairing:
            if publisher.routes is None:
                publisher.routes = {sharing.peer.identifier(): sharing}
            self.publisher = publisher
            self.manager, self.inputs = sharing.manager, sharing.inputs
            # Already subscribed peers cannot count as the newly paired phone.
            self.preexisting = {c.identifier() for char in self.inputs.values()
                                for c in char.subscribedCentrals() or ()}
            publisher.enrolling = self
            self.advertise(self.manager)
            return
        if not self.link or not self.link.target:
            self.stop("Select a specific Bluetooth device.")
            return
        key = self.link.target.identifier()
        if key == sharing.peer.identifier() or (publisher.routes and key in publisher.routes):
            self.stop("That Bluetooth device is already in use in another tab.")
            return
        if publisher.routes is None:
            publisher.routes = {sharing.peer.identifier(): sharing}
        publisher.routes[key] = self
        self.publisher = publisher  # Retain the delegate even if its original tab closes.
        self.manager, self.inputs = sharing.manager, sharing.inputs
        self.published = True
        self.status = "Waiting for input…"
        self.link.connect()
        self.reconcile(time.monotonic())

    @objc.python_method
    def reconcile(self, now):
        """Recover already-subscribed reports for exactly the reserved peer.

        macOS need not deliver a new subscription callback on an existing
        connection. A BLE connection alone is never evidence of a HID route.
        """
        if (not self.manager or not self.published or not self.link or not self.link.target or not self.link.requested
                or self.link.failure or now < self.next_check or self.ready()):
            return
        self.next_check = now + 1
        key = self.link.target.identifier()
        present = set()
        for kind, char in self.inputs.items():
            for central in char.subscribedCentrals() or ():
                if central.identifier() == key:
                    present.add(kind)
                    self.subscribe(self.manager, central, char)
                    if not self.manager:
                        return
        if {KEYBOARD, TOUCH} <= present:
            # Both encrypted input endpoints currently list this exact
            # subscriber. The separate outbound BLE callback can arrive late.
            self.link.input_attached = True

    @objc.python_method
    def advertise(self, manager):
        self.status = "Pair on iPhone…"
        manager.startAdvertising_({CB.CBAdvertisementDataServiceUUIDsKey: [uuid("1812")],
                                       CB.CBAdvertisementDataLocalNameKey: LOCAL_NAME})

    @objc.python_method
    def finish_pairing(self):
        # Keep the selected central pinned in routes after confirmation.
        self.pairing_filter = None
        publisher = self.publisher or self
        if publisher.routes is None:
            publisher.routes = {self.peer.identifier(): self}
        if publisher.enrolling is self:
            publisher.enrolling = None

    @objc.python_method
    def progress(self):
        detail = self.input_progress()
        if self.link and not self.ready():
            if self.link.target and self.ignored_subscriber:
                detail = "Ignored a different Bluetooth connection. Waiting for the selected iPhone.\n" + detail
            return self.link.note + "\n" + detail
        return detail

    @objc.python_method
    def input_progress(self):
        if self.ready():
            return ("Keyboard and touch subscribed.\n"
                    f"macOS accepted {self.sent[TOUCH]} touch reports and "
                    f"{self.sent[KEYBOARD]} keyboard reports. iOS does not confirm each action.")
        if self.kinds:
            channels = [name for kind, name in ((KEYBOARD, "Keyboard"), (TOUCH, "Touch"),
                                                 (POINTER, "Pointer")) if kind in self.kinds]
            return "Subscribed to " + ", ".join(channels) + ". " + self.status
        if self.ignored_subscriber and self.pairing:
            return ("Ignored a Bluetooth phone assigned elsewhere. Still waiting for this iPhone. "
                    "For a saved phone, click Reconnect in Devices.")
        if self.map_requested:
            return "Input layout requested. No input subscriptions yet."
        if self.accessed:
            return "Bluetooth request received. No input subscriptions yet."
        return "No keyboard or touch requests have reached BetterMirroring."

    @objc.python_method
    def stop(self, error=None):
        self.pairing_filter = None
        self.error = error
        self.kinds.clear()
        self.pending.clear()
        self.peer = None
        if self.link:
            self.link.stop()
            self.link = None
        manager, self.manager = self.manager, None
        publisher = self.publisher or self
        self.publisher = None
        if manager and publisher.routes is not None:
            if publisher.enrolling is self:
                publisher.enrolling = None
                manager.stopAdvertising()
            publisher.routes = {key: route for key, route in publisher.routes.items() if route is not self}
            if publisher.routes or publisher.enrolling:
                return
        if manager:
            manager.setDelegate_(None)
            if manager.state() == CB.CBManagerStatePoweredOn:
                manager.stopAdvertising()
                manager.removeAllServices()

    def peripheralManagerDidUpdateState_(self, manager):
        state = manager.state()
        if self.routes is not None:
            if state != CB.CBManagerStatePoweredOn:
                if self.enrolling:
                    self.enrolling.stop("Bluetooth disconnected during pairing.")
                for route in tuple(self.routes.values()):
                    route.stop("Bluetooth disconnected. Reconnect to resume control.")
            return
        if state == CB.CBManagerStatePoweredOn:
            try:
                self.service, self.values, self.inputs = hid_service()
                self.info = device_info()
                manager.addService_(self.info)
            except Exception as exc:
                self.stop(f"Could not publish Bluetooth controls. {exc}")
        elif state == CB.CBManagerStateUnauthorized:
            self.stop("Allow Bluetooth in System Settings → Privacy & Security → Bluetooth.")
        elif state == CB.CBManagerStatePoweredOff:
            self.stop("Turn on Bluetooth on your Mac, then try again.")
        elif state != CB.CBManagerStateUnknown:
            self.stop("Bluetooth peripheral mode is unavailable on this Mac.")

    def peripheralManager_didAddService_error_(self, manager, service, error):
        if service == self.info:
            # Device information is optional. Only advertise after HID is installed.
            manager.addService_(self.service)
            return
        if error:
            self.stop("macOS declined the keyboard and touchscreen. " + error.localizedDescription())
            return
        self.published = True
        if self.link:
            # The system may already have an iPhone connected as a central.
            # Publish on that link without a new accessory advertisement.
            self.status = "Waiting for input…"
            if self.link.target is not None:
                self.link.connect()
            else:
                self.link.start()
            return
        self.advertise(manager)

    def peripheralManagerDidStartAdvertising_error_(self, manager, error):
        route = self.enrolling if self.routes is not None else self
        if not route or route.manager != manager:
            return
        if error:
            route.stop(error.localizedDescription())
        elif not route.peer:
            route.status = "Waiting for iPhone…"

    def peripheralManager_didReceiveReadRequest_(self, manager, request):
        if not self.peer:
            self.status = "Waiting for input…"
        value = self.values.get(request.characteristic())
        result = CB.CBATTErrorReadNotPermitted
        if value is not None:
            if request.offset() > len(value):
                result = CB.CBATTErrorInvalidOffset
            else:
                request.setValue_(value[request.offset():])
                result = CB.CBATTErrorSuccess
                self.accessed = True
                if request.characteristic().UUID() == uuid("2A4B"):
                    self.map_requested = True
        manager.respondToRequest_withResult_(request, result)

    def peripheralManager_didReceiveWriteRequests_(self, manager, requests):
        # Keyboard LEDs and HID suspend/resume do not generate local input.
        result = CB.CBATTErrorSuccess
        for request in requests:
            if request.offset() or len(request.value() or b"") != 1:
                result = CB.CBATTErrorInvalidAttributeValueLength
                break
        if result == CB.CBATTErrorSuccess:
            self.accessed = True
        manager.respondToRequest_withResult_(requests[0], result)

    def peripheralManager_central_didSubscribeToCharacteristic_(self, manager, central, char):
        key = central.identifier()
        route = self if self.routes is None else self.routes.get(key)
        joining = route is None
        if joining:
            if not self.enrolling or key in self.enrolling.preexisting:
                return
            route = self.enrolling
        if manager != route.manager:
            return
        # The OS can re-subscribe a previously paired phone immediately.
        # Never let that claim another tab's slot or stop its advertising.
        if route.pairing_filter and not route.pairing_filter(str(key)):
            route.ignored_subscriber = True
            return
        if joining:
            if route.peer:
                route.stop("Multiple new devices subscribed. Pair one phone at a time.")
                return
            self.routes[key] = route
        route.subscribe(manager, central, char)

    @objc.python_method
    def subscribe(self, manager, central, char):
        if self.link and not self.link.accepts(central):
            # Publishing HID can wake other paired devices before the chosen
            # phone subscribes. As on shared routes, only the exact target
            # may contribute reports. Leave its request and deadline intact.
            self.ignored_subscriber = True
            return
        if self.peer and self.peer.identifier() != central.identifier():
            self.stop("Multiple devices connected. Pair only the mirrored iPhone.")
            return
        self.peer = central
        if self.pairing and (self.routes is None or self.enrolling is self):
            manager.stopAdvertising()
        self.kinds.update(k for k, c in self.inputs.items() if c == char)
        if KEYBOARD in self.kinds and TOUCH not in self.kinds:
            self.status = "Waiting for touch…"
        elif TOUCH in self.kinds and KEYBOARD not in self.kinds:
            self.status = "Waiting for keyboard…"
        else:
            self.status = "Waiting for input…"

    def peripheralManager_central_didUnsubscribeFromCharacteristic_(self, manager, central, char):
        route = self if self.routes is None else self.routes.get(central.identifier())
        if route and manager == route.manager and route.peer and route.peer.identifier() == central.identifier():
            route.stop("Bluetooth disconnected. Reconnect to resume control.")

    @objc.python_method
    def ready(self):
        if not self.peer or not self.manager:
            return False
        if self.link and (self.link.failure or
                          not self.link.accepts(self.peer) or
                          (self.link.target is not None and not (self.link.attached or self.link.input_attached))):
            return False
        return {KEYBOARD, TOUCH} <= self.kinds

    @objc.python_method
    def send(self, kind, data):
        if not self.ready():
            return
        # A false return means CoreBluetooth hasn't accepted the report. Never
        # retry a delivered key or send to all subscribed devices.
        if kind == KEYBOARD:
            # A burst of macOS key events can outpace a single notification
            # window. Keep the same age bound and leave space for touch.
            if self.skip_key or len(self.pending) >= 128:
                if not self.skip_key:
                    self.drop_typing()
                # Don't forward the tail of a partially discarded shortcut.
                self.skip_key = data != IDLE
                return
        elif sum(k == TOUCH for k, _, _ in self.pending) >= 32:
            self.stop("Bluetooth fell behind. Reconnect to continue.")
            return
        self.pending.append((kind, data, time.monotonic()))
        if len(self.pending) == 1:
            self.flush()

    @objc.python_method
    def drop_typing(self):
        # Discard only unsent keyboard input. Release any key or modifier
        # already accepted by macOS, on this route and this peer alone.
        self.typing_warning = True
        self.pending = deque(packet for packet in self.pending if packet[0] != KEYBOARD)
        self.pending.appendleft((KEYBOARD, IDLE, time.monotonic()))

    @objc.python_method
    def flush(self):
        if not self.ready():
            self.pending.clear()
            return
        while self.pending:
            kind, data, then = self.pending[0]
            if time.monotonic() - then > .25:
                if kind == TOUCH:
                    self.stop("Bluetooth timed out. Reconnect to continue.")
                    return
                if data != IDLE:
                    self.drop_typing()
                    continue
            if not self.manager.updateValue_forCharacteristic_onSubscribedCentrals_(
                    data, self.inputs[kind], [self.peer]):
                return
            self.sent[kind] += 1
            self.pending.popleft()

    def peripheralManagerIsReadyToUpdateSubscribers_(self, manager):
        for route in (self,) if self.routes is None else tuple(self.routes.values()):
            if manager == route.manager:
                route.flush()
