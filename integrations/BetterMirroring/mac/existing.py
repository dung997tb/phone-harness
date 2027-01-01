"""Reuse a live BLE connection or explicitly look for a previously paired device."""
from collections import Counter
import time

import CoreBluetooth as CB
import objc
from Foundation import NSObject, NSUUID

# Current Time, Battery and Device Information. These are discovery filters,
# not proof that a returned peer is an iPhone or on a particular account.
SERVICES = ("1805", "180F", "180A")


def paired_devices():
    objc.loadBundle("IOBluetooth", {}, bundle_path="/System/Library/Frameworks/IOBluetooth.framework",
                    scan_classes=False)
    devices = objc.lookUpClass("IOBluetoothDevice").pairedDevices() or ()
    return [device for device in devices if device.isPaired()]


def paired_names(phones_only=False):
    """Local hints for discovery, never used as authorization to send input."""
    try:
        devices = paired_devices()
    except (objc.error, AttributeError, ImportError):
        return set()
    names = [(device.name() or "").strip().casefold() for device in devices]
    counts = Counter(names)
    # Class 2 is a phone. BLE-only links often have no class (0 or 31).
    return {name for name, device in zip(names, devices) if name and counts[name] == 1
            and (not phones_only or device.deviceClassMajor() in (0, 2, 31) or "iphone" in name)}


class ExistingLink(NSObject, protocols=[objc.protocolNamed("CBCentralManagerDelegate")]):
    # The HID service is published asynchronously before start() is called.
    manager = target = failure = None
    saved_key = ""
    attached = requested = input_attached = False
    scanning = nearby = False
    query = None
    candidates = ()
    note = "Publishing keyboard and touch…"

    @objc.python_method
    def waiting_for_permission(self, now):
        if self.failure or not self.manager or self.manager.state() != CB.CBManagerStateUnknown:
            return False
        # The video timer ticks at 60 Hz. Avoid polling system privacy services at that rate.
        if now >= self.permission_check:
            self.permission_check = now + 1
            self.permission_pending = CB.CBManager.authorization() == CB.CBManagerAuthorizationNotDetermined
        return self.permission_pending

    @objc.python_method
    def start(self):
        self.target = None
        self.attached = False
        self.candidates = []
        self.failure = None
        self.seen = {}
        self.allowed = set()
        self.note = "Checking active Bluetooth connections…"
        self.permission_check = 0
        self.permission_pending = False
        self.check_at = self.deadline = 0
        self.manager = CB.CBCentralManager.alloc().initWithDelegate_queue_options_(
            self, None, {CB.CBCentralManagerOptionShowPowerAlertKey: False})

    @objc.python_method
    def connected(self):
        # Only devices already connected to macOS. No nearby-device scan,
        # iCloud lookup, remote attribute reads or stored peer identifiers.
        services = [CB.CBUUID.UUIDWithString_(code) for code in SERVICES]
        return self.manager.retrieveConnectedPeripheralsWithServices_(services)

    @objc.python_method
    def saved_peer(self, key):
        """A known identifier can be offered for selection, even while offline."""
        identifier = NSUUID.alloc().initWithUUIDString_(key)
        if not identifier or not self.manager or self.manager.state() != CB.CBManagerStatePoweredOn:
            return None
        peers = self.manager.retrievePeripheralsWithIdentifiers_([identifier]) or ()
        matches = [p for p in peers if p.identifier() == identifier and (p.name() or "").strip()]
        return matches[0] if len(matches) == 1 else None

    @objc.python_method
    def reserve_saved(self, peer, key):
        if not key or self.scanning or self.target or self.failure or self.nearby:
            return False
        current = self.saved_peer(key)
        if (not current or current.identifier() != peer.identifier()
                or current.name() != peer.name()):
            return False
        self.target = current
        self.saved_key = key
        self.candidates = []
        self.deadline = time.monotonic() + 10
        return True

    @objc.python_method
    def check(self, now):
        if not self.manager or self.failure:
            return
        if self.target is not None:
            if not self.attached and not self.input_attached and now >= self.deadline:
                self.failure = ("The iPhone did not respond. Unlock it and choose it in Paired Devices again, "
                                "or click Pair for Control and follow the AssistiveTouch steps.")
            return
        if self.scanning:
            if now >= self.deadline:
                self.manager.stopScan()
                self.scanning = False
                self.allowed = set()
                self.candidates = sorted(self.seen.values(), key=lambda pair: pair[0].casefold())
                self.seen.clear()
                self.note = ("Choose a device matching a saved Bluetooth name." if self.candidates
                             else "No nearby Bluetooth names matched a saved device.")
                self.deadline = now + 20
            return
        if self.nearby and now < self.deadline:
            return
        self.nearby = False
        self.query = None
        if self.manager.state() != CB.CBManagerStatePoweredOn or now < self.check_at:
            return
        self.check_at = now + 2
        found = {}
        for peer in self.connected():
            name = (peer.name() or "").strip()
            if name:
                found[peer.identifier()] = (name, peer)
        self.candidates = sorted(found.values(), key=lambda pair: pair[0].casefold())
        self.note = ("Select your iPhone from active Bluetooth devices." if self.candidates else
                     "No named device with a matching live Bluetooth link yet.")

    @objc.python_method
    def find_saved(self, phones_only=False, query=None):
        if not self.manager or self.failure or self.target or self.scanning:
            return
        if self.manager.state() != CB.CBManagerStatePoweredOn:
            return
        self.candidates = []
        self.query = query.strip().casefold() if query else None
        self.allowed = {self.query} if self.query else paired_names(phones_only=phones_only)
        if not self.allowed:
            self.note = "No unambiguous saved Bluetooth names were available."
            return
        self.deadline = time.monotonic() + 8
        self.scanning = self.nearby = True
        self.note = "Looking for saved devices nearby…"
        # iOS doesn't necessarily advertise a service UUID. Keep only matches
        # to unambiguous saved names, then let the user choose explicitly.
        self.manager.scanForPeripheralsWithServices_options_(None, None)

    def centralManager_didDiscoverPeripheral_advertisementData_RSSI_(self, manager, peer, data, rssi):
        if not self.scanning or self.manager != manager or self.target:
            return
        if not data.get(CB.CBAdvertisementDataIsConnectable, True):
            return
        name = (peer.name() or "").strip()
        if name.casefold() in self.allowed:
            self.seen[peer.identifier()] = (name, peer)

    @objc.python_method
    def reserve(self, peer, nearby=False):
        """Pin a specific CoreBluetooth peer before publishing any input services."""
        if self.target is not None or not self.manager or self.failure:
            return False
        if (self.scanning or self.nearby != nearby or
                self.manager.state() != CB.CBManagerStatePoweredOn):
            return False
        name = (peer.name() or "").strip().casefold()
        if nearby:
            matches = [p for label, p in self.candidates if label.casefold() == name]
            allowed = name == self.query if self.query else name in paired_names()
            if (time.monotonic() >= self.deadline or matches != [peer] or not allowed):
                self.note = "That selection expired or was ambiguous. Try again."
                self.candidates = []
                return False
        # A system link can disappear while the user is choosing. Never fall
        # back to another device with a similar name or to general discovery.
        else:
            matches = {p.identifier() for p in self.connected()
                       if (p.name() or "").strip().casefold() == name}
            if not name or matches != {peer.identifier()}:
                self.note = "That connection ended or became ambiguous. Check again."
                self.candidates = []
                return False
        self.target = peer
        self.candidates = []
        self.deadline = time.monotonic() + 10
        return True

    @objc.python_method
    def connect(self):
        if self.requested or self.failure or not self.manager or self.target is None:
            return
        self.requested = True
        self.deadline = time.monotonic() + 10
        self.note = "Connecting to the selected device…"
        self.manager.connectPeripheral_options_(self.target, None)

    @objc.python_method
    def choose(self, peer, nearby=False):
        if self.reserve(peer, nearby):
            self.connect()

    @objc.python_method
    def accepts(self, central):
        return self.target is None or self.target.identifier() == central.identifier()

    @objc.python_method
    def unambiguous(self, central, video_name):
        # The paired-phone listener can receive a direct iOS subscription even
        # when the phone isn't visible as a peripheral. Never silently choose
        # among several visible links or supersede an active nearby search.
        if self.nearby or not central:
            return False
        names = {p.identifier(): p.name().strip().casefold() for p in self.connected()
                 if (p.name() or "").strip()}
        if not names:
            return True
        name = names.get(central.identifier())
        return (len(names) == 1 and bool(name) and
                (not video_name or video_name.casefold() in ("iphone", name)))

    def centralManagerDidUpdateState_(self, manager):
        if manager != self.manager:
            return
        state = manager.state()
        if state == CB.CBManagerStatePoweredOn:
            self.check(time.monotonic())
        elif state != CB.CBManagerStateUnknown:
            self.failure = "Bluetooth is unavailable. Check Bluetooth access for BetterMirroring."

    def centralManager_didConnectPeripheral_(self, manager, peer):
        if manager == self.manager and peer == self.target and not self.failure:
            self.attached = True
            self.note = "Bluetooth link active. Waiting for keyboard and touch."

    def centralManager_didFailToConnectPeripheral_error_(self, manager, peer, error):
        if manager == self.manager and peer == self.target:
            self.failure = "BetterMirroring could not use the selected Bluetooth connection."

    def centralManager_didDisconnectPeripheral_error_(self, manager, peer, error):
        if manager == self.manager and peer == self.target:
            self.attached = self.input_attached = False
            self.failure = "The selected Bluetooth connection ended."

    @objc.python_method
    def stop(self):
        manager, self.manager = self.manager, None
        if manager:
            manager.setDelegate_(None)
            if self.scanning:
                manager.stopScan()
            if self.requested and self.target is not None and manager.state() == CB.CBManagerStatePoweredOn:
                # Release the app's local request only. Do not forget the peer.
                manager.cancelPeripheralConnection_(self.target)
        self.target = None
        self.candidates = []
        self.allowed = set()
        self.seen = {}
        self.scanning = self.nearby = False
        self.query = None
        self.attached = self.requested = self.input_attached = False
