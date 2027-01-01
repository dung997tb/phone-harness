"""Offscreen AppKit controls, simulated Bluetooth callbacks, no radio or discovery."""
from importlib.util import find_spec
import sys
import unittest
from unittest.mock import MagicMock, patch

from . import ROOT

sys.path.insert(0, str(ROOT / "mac"))


@unittest.skipUnless(sys.platform == "darwin" and find_spec("CoreBluetooth") and find_spec("AppKit"),
                     "macOS Bluetooth control menu")
class PickerTests(unittest.TestCase):
    def setUp(self):
        import preview
        from existing import CB
        self.cb = CB
        preview.A.NSApplication.sharedApplication()
        self.central = self.enterContext(patch.object(CB, "CBCentralManager"))
        self.peripheral = self.enterContext(patch.object(CB, "CBPeripheralManager"))
        self.saved = self.enterContext(patch("existing.paired_devices", return_value=[]))
        self.app = preview.Preview.new()
        self.app.make_window()
        self.picker = self.app.welcome.picker
        self.addCleanup(self.app.idle)
        self.addCleanup(self.app.disconnect)
        self.addCleanup(self.picker.reset)
        self.phone = self.peer("Studio iPhone", "A")

    @staticmethod
    def peer(name, key, major=2):
        peer = MagicMock()
        peer.name.return_value = name
        peer.identifier.return_value = key
        peer.deviceClassMajor.return_value = major
        return peer

    def open(self, *devices):
        self.picker.button.performClick_(None)
        link = self.picker.link
        self.manager = link.manager
        self.manager.state.return_value = self.cb.CBManagerStatePoweredOn
        self.connected = self.manager.retrieveConnectedPeripheralsWithServices_
        self.connected.return_value = list(devices)
        link.check(1)
        self.picker.timer.invalidate()
        self.picker.timer = None
        self.picker.refresh()
        return self.picker.menu()

    def start(self):
        from session import Session
        session = Session()
        session.worker = MagicMock()
        session.name, session.pin = "BetterMirroring TEST", "0000"
        with patch("preview.Session", return_value=session):
            self.app.welcome.start.performClick_(None)
        self.assertTrue(self.app.welcome.control_row.isHidden())
        self.assertIsNone(self.picker.selection)
        self.assertEqual(self.app.welcome.destination.stringValue(), session.name)
        return session

    def test_empty_default_and_disabled_bluetooth(self):
        self.central.alloc.assert_not_called()
        self.assertEqual(self.picker.button.accessibilityLabel(), "Bluetooth control")
        self.assertEqual(self.picker.button.accessibilityValue(), "Paired Devices…")
        menu = self.open()
        self.assertFalse(menu.itemWithTitle_("No connected devices found").isEnabled())
        self.assertTrue(menu.itemWithTitle_("Find by iPhone name…").isEnabled())
        self.assertTrue(menu.itemWithTitle_("Refresh connections").isEnabled())
        self.manager.state.return_value = self.cb.CBManagerStatePoweredOff
        self.assertFalse(self.picker.menu().itemWithTitle_("Bluetooth unavailable").isEnabled())
        self.start()
        self.assertIsNone(self.app.device)
        self.peripheral.alloc.assert_not_called()

    def test_lookup_cancel_and_late_callback_are_inert(self):
        self.picker.button.performClick_(None)
        timer = self.picker.timer
        self.assertIsNotNone(timer)
        self.picker.button.performClick_(None)
        self.picker.poll_(timer)
        self.assertFalse(timer.isValid())
        self.assertIsNone(self.picker.link)
        self.assertEqual(self.picker.button.title(), "Paired Devices…")
        self.assertIsNone(self.app.device)

    def test_custom_named_live_ble_link_does_not_need_a_saved_phone_class(self):
        from existing import paired_names
        phone = self.peer("Desk", "A", 0)
        menu = self.open(phone)
        self.assertTrue(menu.itemWithTitle_("Desk").isEnabled())
        self.assertIsNone(self.picker.selection)
        self.saved.return_value = [phone]
        self.assertIn("desk", paired_names(phones_only=True))
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Desk"))
        self.assertEqual(self.picker.take().target, phone)
        self.manager.connectPeripheral_options_.assert_not_called()

    def test_find_by_name_requires_selection_then_control_check(self):
        import AppKit as a
        menu = self.open()
        with patch("control_picker.A.NSAlert") as alerts:
            menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Find by iPhone name…"))
            sheet = alerts.new.return_value
            field, = sheet.setAccessoryView_.call_args.args
            field.setStringValue_(" Desk ")
            _, search = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            search(a.NSAlertFirstButtonReturn)
        link = self.picker.link
        self.assertTrue(link.scanning)
        for name in ("Other", "desk"):
            link.centralManager_didDiscoverPeripheral_advertisementData_RSSI_(
                self.manager, self.peer(name, name), {}, -42)
        link.check(link.deadline)
        self.manager.connectPeripheral_options_.assert_not_called()
        menu = self.picker.menu()
        self.assertIsNone(menu.itemWithTitle_("Other"))
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("desk"))
        self.start()
        self.assertIsNotNone(self.app.device.link.target)
        self.assertIsNone(self.app.controls)

    def test_minimum_layout_and_ended_state_in_both_themes(self):
        import preview_ui as ui
        from .test_mac_preview import MacTests
        root = self.app.window.contentView()
        self.app.window.setContentSize_(self.app.window.contentMinSize())
        welcome = self.app.welcome
        for theme in (1, 2):
            ui.apply_appearance(theme)
            for ended, error in ((False, None), (True, None), (True, "Unable to connect.")):
                welcome.show(ended=ended, error=error)
                self.app.layout()
                self.assertFalse(welcome.control_row.isHidden())
                self.assertTrue(ui.A.NSContainsRect(welcome.bounds(), welcome.card.frame()))
                self.assertFalse(ui.A.NSIntersectsRect(welcome.control_row.frame(), welcome.start.frame()))
                self.assertFalse(ui.A.NSIntersectsRect(welcome.control_row.frame(), welcome.detail.frame()) and error)
                for button in (self.picker.button, welcome.start):
                    MacTests().assert_button_clickable(root, button)
                self.assertLess(self.picker.hint.intrinsicContentSize().width, self.picker.hint.bounds().size.width)

    def test_multiple_choices_and_duplicates(self):
        second = self.peer("Work", "B")
        self.saved.return_value = [second, self.peer("Speakers", "C", 4)]
        menu = self.open(second, self.phone, self.peer("Speakers", "C", 4))
        self.assertIsNone(menu.itemWithTitle_("Speakers"))
        self.assertIsNone(self.picker.selection)
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Work"))
        self.assertEqual(self.picker.selection[1], second)
        self.assertFalse(menu.itemWithTitle_("Choose a paired iPhone for control only").isEnabled())
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Choose later"))
        self.assertIsNone(self.picker.selection)
        self.picker.reset()
        menu = self.open(self.phone, self.peer("studio IPHONE", "C"))
        self.assertFalse(menu.itemWithTitle_("Studio iPhone (duplicate name)").isEnabled())

    def test_saved_scan_is_explicit_and_expires(self):
        self.saved.return_value = [self.phone]
        menu = self.open()
        self.manager.scanForPeripheralsWithServices_options_.assert_not_called()
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Find saved phones…"))
        link = self.picker.link
        self.assertTrue(link.scanning)
        link.centralManager_didDiscoverPeripheral_advertisementData_RSSI_(self.manager, self.phone, {}, -45)
        link.check(link.deadline)
        menu = self.picker.menu()
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Studio iPhone"))
        self.assertTrue(self.picker.selection)
        link.deadline = 0
        self.start()
        self.assertIsNone(self.app.device)
        self.manager.connectPeripheral_options_.assert_not_called()
        self.assertIn("View only", self.app.notice)

    def test_same_name_replacement_and_late_duplicate_never_receive_input(self):
        for current in ([self.peer("Studio iPhone", "C")], [self.phone, self.peer("Studio iPhone", "B")]):
            menu = self.open(self.phone)
            menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Studio iPhone"))
            self.connected.return_value = current
            self.assertIsNone(self.picker.take())
            self.manager.connectPeripheral_options_.assert_not_called()

    def select_live(self):
        menu = self.open(self.phone)
        self.assertIsNone(self.picker.selection)
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_("Studio iPhone"))
        self.manager.connectPeripheral_options_.assert_not_called()
        session = self.start()
        device = self.app.device
        self.assertEqual(device.link.target, self.phone)
        pm = device.manager
        pm.state.return_value = self.cb.CBManagerStatePoweredOn
        device.peripheralManagerDidUpdateState_(pm)
        device.peripheralManager_didAddService_error_(pm, device.service, None)
        self.manager.connectPeripheral_options_.assert_called_once_with(self.phone, None)
        pm.startAdvertising_.assert_not_called()
        device.link.centralManager_didConnectPeripheral_(self.manager, self.phone)
        return session, device, pm

    def test_wrong_subscriber_is_denied(self):
        from reports import KEYBOARD
        from digitizer import TOUCH
        _, device, pm = self.select_live()
        other = self.peer("Studio iPhone", "C")
        for kind in (KEYBOARD, TOUCH):
            device.peripheralManager_central_didSubscribeToCharacteristic_(pm, other, device.inputs[kind])
        self.app.tick_(None)
        self.assertFalse(device.ready())
        self.assertIsNone(device.error)
        self.assertIsNone(device.peer)
        self.assertTrue(device.ignored_subscriber)
        self.assertIs(device.link.target, self.phone)
        self.assertIsNone(self.app.controls)
        self.assertIs(self.app.device, device)
        self.manager.cancelPeripheralConnection_.assert_not_called()
        pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def subscribe_and_mirror(self, name):
        from reports import KEYBOARD
        from digitizer import TOUCH
        from .test_airplay import encode
        from PIL import Image
        session, device, pm = self.select_live()
        for kind in (KEYBOARD, TOUCH):
            self.assertIsNone(self.app.controls)
            device.peripheralManager_central_didSubscribeToCharacteristic_(pm, self.phone, device.inputs[kind])
            self.app.tick_(None)
        self.assertIsNone(self.app.controls)
        session.receiver = MagicMock(video_name=name, audio=None)
        session.screen.video(next(encode([Image.new("RGB", (240, 360), "red")])))
        with patch("preview.A.NSAlert"):
            self.app.tick_(None)
        pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        return pm

    def test_saved_link_waits_for_confirmation_and_targets_only_that_subscriber(self):
        self.app.phone.subscriber = "A"
        pm = self.subscribe_and_mirror("Studio iPhone")
        self.assertIsNone(self.app.controls)
        self.app.canvas.touch(None, "down")
        pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        self.assertIn("Studio iPhone", self.app.enable_button.toolTip())
        self.app.enable_button.performClick_(None)
        self.assertTrue(self.app.controls.valid())
        self.assertIn("Studio iPhone", self.app.status.stringValue())
        self.app.controls.key(0, "a")
        sent = pm.updateValue_forCharacteristic_onSubscribedCentrals_.call_args_list
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(call.args[2] == [self.phone] for call in sent))

    def test_conflicting_names_leave_video_view_only(self):
        self.subscribe_and_mirror("Other iPhone")
        self.assertIsNone(self.app.controls)
        self.assertIsNone(self.app.device)
        self.assertIn("View only", self.app.status.stringValue())

    def test_saved_target_requires_selection_and_same_identifier_on_retrieval(self):
        from Foundation import NSUUID
        key = NSUUID.UUID()
        known = self.peer("My phone", key)
        impostor = self.peer("My phone", NSUUID.UUID())
        for current, valid in (([impostor], False), ([known], True)):
            self.open()
            self.picker.saved_key = str(key)
            retrieve = self.manager.retrievePeripheralsWithIdentifiers_
            retrieve.return_value = [known]
            menu = self.picker.menu()
            self.assertIsNone(self.picker.selection)
            title = f"My phone  (…{str(key)[-6:]})"
            menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_(title))
            self.manager.connectPeripheral_options_.assert_not_called()
            retrieve.return_value = current
            link = self.picker.take()
            self.assertEqual(bool(link), valid)
            if link:
                self.assertIs(link.target, known)
                link.stop()
            self.manager.connectPeripheral_options_.assert_not_called()

    def test_another_tab_claiming_saved_target_invalidates_an_open_choice(self):
        from Foundation import NSUUID
        key = NSUUID.UUID()
        peer = self.peer("Studio", key)
        choices = {str(key): "Saved"}
        self.picker.saved_choices = choices.copy
        self.open()
        self.manager.retrievePeripheralsWithIdentifiers_.return_value = [peer]
        menu = self.picker.menu()
        title = f"Saved · Studio  (…{str(key)[-6:]})"
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_(title))
        self.assertIsNotNone(self.picker.selection)
        choices.clear()
        self.assertIsNone(self.picker.take())
        self.manager.connectPeripheral_options_.assert_not_called()
        self.peripheral.alloc.assert_not_called()
