"""Simulate the system connection list and HID callbacks without touching a radio."""
from importlib.util import find_spec
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from . import ROOT

sys.path.insert(0, str(ROOT / "mac"))


@unittest.skipUnless(
    sys.platform == "darwin" and all(find_spec(m) for m in ("AppKit", "CoreBluetooth", "Quartz")),
    "macOS preview needs the optional PyObjC frameworks",
)
class ExistingTests(unittest.TestCase):
    def setUp(self):
        from existing import CB, ExistingLink
        from peripheral import Peripheral
        self.cb = CB
        self.device = Peripheral.new()
        with patch.object(CB, "CBPeripheralManager"):
            self.device.start(existing=True)
        self.pm = self.device.manager
        self.pm.state.return_value = CB.CBManagerStatePoweredOn
        self.device.peripheralManagerDidUpdateState_(self.pm)
        self.device.peripheralManager_didAddService_error_(self.pm, self.device.info, None)
        self.link = self.device.link
        self.assertIsInstance(self.link, ExistingLink)
        self.addCleanup(self.device.stop)
        with patch.object(CB, "CBCentralManager"):
            self.device.peripheralManager_didAddService_error_(self.pm, self.device.service, None)
        self.cm = self.link.manager
        self.cm.state.return_value = CB.CBManagerStatePoweredOn
        self.phone = self.peer("Test Phone", "A")
        self.lookup = self.cm.retrieveConnectedPeripheralsWithServices_
        self.lookup.return_value = [self.phone]

    @staticmethod
    def peer(name, code):
        item = MagicMock()
        item.name.return_value = name
        item.identifier.return_value = code
        return item

    def subscribe(self, kind, peer=None):
        self.device.peripheralManager_central_didSubscribeToCharacteristic_(
            self.pm, peer or self.phone, self.device.inputs[kind])

    def test_lookup_is_not_pairing(self):
        self.lookup.return_value = [self.phone, self.phone, self.peer(None, "X")]
        self.link.centralManagerDidUpdateState_(self.cm)
        self.assertEqual(self.link.candidates, [("Test Phone", self.phone)])
        self.pm.startAdvertising_.assert_not_called()
        self.cm.scanForPeripheralsWithServices_options_.assert_not_called()
        self.cm.connectPeripheral_options_.assert_not_called()
        self.assertFalse(self.device.ready())

    def test_selection_rechecks_the_device_not_its_name(self):
        self.link.check(1)
        self.lookup.return_value = [self.peer("Test Phone", "B")]
        self.link.choose(self.phone)
        self.cm.connectPeripheral_options_.assert_not_called()
        self.assertIn("ended", self.link.note)
        self.assertIsNone(self.link.target)

    def test_link_and_both_inputs_are_needed(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        self.link.check(1)
        self.link.choose(self.phone)
        self.cm.connectPeripheral_options_.assert_called_once_with(self.phone, None)
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        self.assertFalse(self.device.ready())
        self.subscribe(KEYBOARD)
        self.assertFalse(self.device.ready())
        self.subscribe(TOUCH)
        self.assertTrue(self.device.ready())
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        self.link.centralManager_didDisconnectPeripheral_error_(self.cm, self.phone, None)
        self.assertFalse(self.device.ready())

    def test_iphone_can_already_be_the_central(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        self.lookup.return_value = []
        self.link.check(1)
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.assertTrue(self.device.ready())
        self.cm.connectPeripheral_options_.assert_not_called()

    def second_route(self, phone):
        from existing import ExistingLink
        from peripheral import Peripheral
        link = ExistingLink.new()
        with patch.object(self.cb, "CBCentralManager"):
            link.start()
        manager = link.manager
        manager.state.return_value = self.cb.CBManagerStatePoweredOn
        manager.retrieveConnectedPeripheralsWithServices_.return_value = [phone]
        self.assertTrue(link.reserve(phone))
        route = Peripheral.new()
        route.start(reserved=link, sharing=self.device)
        self.addCleanup(route.stop)
        link.centralManager_didConnectPeripheral_(manager, phone)
        return route

    def test_short_keyboard_burst_waits_for_capacity_without_losing_control(self):
        from digitizer import TOUCH
        from reports import KEYBOARD, IDLE, key_report
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        update = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        update.return_value = False
        burst = [report for char in "abcdefghijklmnopqrstuvwx" for report in (key_report(char), IDLE)]
        for report in burst:
            self.device.send(KEYBOARD, report)
        self.assertTrue(self.device.ready())
        self.assertEqual(len(self.device.pending), 48)
        update.assert_called_once()
        update.reset_mock()
        update.return_value = True
        self.device.peripheralManagerIsReadyToUpdateSubscribers_(self.pm)
        self.assertEqual([call.args[0] for call in update.call_args_list], burst)
        self.assertTrue(all(call.args[2] == [self.phone] for call in update.call_args_list))
        self.assertEqual(self.device.sent[KEYBOARD], 48)
        self.assertFalse(self.device.typing_warning)
        self.pm.removeAllServices.assert_not_called()

    def test_expired_keyboard_backlog_releases_modifier_and_never_replays_text(self):
        from digitizer import TOUCH
        from reports import KEYBOARD, IDLE, keys
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        update = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        update.side_effect = [True, False, True]
        with patch("peripheral.time.monotonic", return_value=5):
            for report in keys("cmd+a"):
                self.device.send(KEYBOARD, report)
        with patch("peripheral.time.monotonic", return_value=5.3):
            self.device.peripheralManagerIsReadyToUpdateSubscribers_(self.pm)
        self.assertEqual(update.call_count, 3)
        update.assert_called_with(IDLE, self.device.inputs[KEYBOARD], [self.phone])
        self.assertTrue(self.device.ready())
        self.assertTrue(self.device.typing_warning)
        self.assertFalse(self.device.pending)

    def test_typing_overflow_keeps_the_other_phones_queue_and_pending_touch(self):
        from digitizer import TOUCH, EMPTY
        from reports import KEYBOARD, IDLE, key_report
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        second = self.peer("Work", "B")
        other = self.second_route(second)
        self.subscribe(KEYBOARD, second)
        self.subscribe(TOUCH, second)
        update = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        update.return_value = False
        other.send(KEYBOARD, IDLE)
        for _ in range(64):
            self.device.send(KEYBOARD, key_report("b"))
            self.device.send(KEYBOARD, IDLE)
        self.device.send(TOUCH, EMPTY)
        self.device.send(KEYBOARD, key_report("c"))
        self.device.send(KEYBOARD, IDLE)
        self.assertTrue(self.device.typing_warning)
        update.reset_mock()
        update.return_value = True
        self.device.peripheralManagerIsReadyToUpdateSubscribers_(self.pm)
        self.assertEqual([(c.args[0], c.args[2]) for c in update.call_args_list],
                         [(IDLE, [self.phone]), (EMPTY, [self.phone]), (IDLE, [second])])
        self.assertTrue(self.device.ready() and other.ready())

    def test_shared_hid_isolates_subscribers_queues_and_shutdown(self):
        from digitizer import TOUCH, EMPTY
        from reports import KEYBOARD, IDLE
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        second = self.peer("Work", "B")
        other = self.second_route(second)
        self.assertFalse(other.ready())
        self.subscribe(KEYBOARD, second)
        self.subscribe(TOUCH, self.peer("Unknown", "C"))
        self.assertFalse(other.ready())
        self.subscribe(TOUCH, second)
        self.assertTrue(other.ready())
        send = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        send.side_effect = [False, True, True, True]
        self.device.send(KEYBOARD, IDLE)
        other.send(TOUCH, EMPTY)
        self.device.peripheralManagerIsReadyToUpdateSubscribers_(self.pm)
        self.assertEqual([call.args[2] for call in send.call_args_list],
                         [[self.phone], [second], [self.phone]])
        self.device.stop()
        self.pm.removeAllServices.assert_not_called()
        self.assertTrue(other.ready())
        other.send(KEYBOARD, IDLE)
        send.assert_called_with(IDLE, self.device.inputs[KEYBOARD], [second])
        other.stop()
        self.pm.removeAllServices.assert_called_once()

    def test_shared_hid_rejects_duplicate_and_releases_only_departing_phone(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        duplicate = self.second_route(self.phone)
        self.assertIn("already in use", duplicate.error)
        second = self.peer("Work", "B")
        other = self.second_route(second)
        self.subscribe(KEYBOARD, second)
        self.subscribe(TOUCH, second)
        self.device.peripheralManager_central_didUnsubscribeFromCharacteristic_(
            self.pm, second, self.device.inputs[TOUCH])
        self.assertFalse(other.ready())
        self.assertTrue(self.device.ready())
        self.pm.removeAllServices.assert_not_called()

    def test_unrelated_subscriptions_do_not_cancel_or_take_over_a_selected_link(self):
        from digitizer import TOUCH, EMPTY
        from reports import KEYBOARD, IDLE
        other = self.peer("Test Phone", "other")
        self.link.choose(self.phone)
        self.subscribe(KEYBOARD, other)
        self.subscribe(TOUCH, other)
        self.assertIsNone(self.device.error)
        self.assertIsNone(self.device.peer)
        self.assertFalse(self.device.kinds)
        self.assertTrue(self.device.ignored_subscriber)
        self.assertIs(self.link.target, self.phone)
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH, other)
        self.device.send(KEYBOARD, IDLE)
        send = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        send.assert_not_called()
        self.assertFalse(self.device.ready())
        self.subscribe(TOUCH)
        self.assertTrue(self.device.ready())
        self.subscribe(KEYBOARD, other)
        self.device.peripheralManager_central_didUnsubscribeFromCharacteristic_(
            self.pm, other, self.device.inputs[KEYBOARD])
        self.assertTrue(self.device.ready())
        self.device.send(TOUCH, EMPTY)
        send.assert_called_once_with(EMPTY, self.device.inputs[TOUCH], [self.phone])
        self.cm.cancelPeripheralConnection_.assert_not_called()
        self.device.peripheralManager_central_didUnsubscribeFromCharacteristic_(
            self.pm, self.phone, self.device.inputs[TOUCH])
        self.assertFalse(self.device.ready())
        self.cm.cancelPeripheralConnection_.assert_called_once_with(self.phone)

    def test_unrelated_subscriber_cannot_extend_the_selected_links_timeout(self):
        from reports import KEYBOARD
        self.link.choose(self.phone)
        deadline = self.link.deadline
        self.subscribe(KEYBOARD, self.peer("Test Phone", "unselected"))
        self.link.check(deadline + 1)
        self.assertIn("did not respond", self.link.failure)
        self.assertFalse(self.device.ready())
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_timeout_and_late_callback(self):
        self.link.choose(self.phone)
        self.link.check(time.monotonic() + 15)
        self.assertIn("did not respond", self.link.failure)
        self.device.stop()
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        self.assertFalse(self.link.attached)
        self.cm.cancelPeripheralConnection_.assert_called_once_with(self.phone)

    def test_find_saved_is_bounded_and_needs_explicit_selection(self):
        with patch("existing.paired_names", return_value={"test phone"}):
            self.link.find_saved()
            self.cm.scanForPeripheralsWithServices_options_.assert_called_once_with(None, None)
            discovered = self.link.centralManager_didDiscoverPeripheral_advertisementData_RSSI_
            discovered(self.cm, self.peer("Other", "B"), {}, -9)
            discovered(self.cm, self.phone, {self.cb.CBAdvertisementDataIsConnectable: False}, -40)
            self.assertFalse(self.link.seen)
            discovered(self.cm, self.phone, {}, -55)
            self.link.check(self.link.deadline)
            self.cm.stopScan.assert_called_once()
            self.cm.connectPeripheral_options_.assert_not_called()
            self.assertEqual(self.link.candidates, [("Test Phone", self.phone)])
            self.assertFalse(self.link.allowed)
            self.assertFalse(self.link.seen)
            self.link.choose(self.phone, nearby=True)
            self.cm.connectPeripheral_options_.assert_called_once_with(self.phone, None)
            self.assertFalse(self.device.ready())

    def test_nearby_names_are_not_proof_of_identity(self):
        with patch("existing.paired_names", return_value={"test phone"}):
            self.link.find_saved()
            for peer in (self.phone, self.peer("Test Phone", "B")):
                self.link.centralManager_didDiscoverPeripheral_advertisementData_RSSI_(
                    self.cm, peer, {}, -55)
            self.link.check(self.link.deadline)
            self.link.choose(self.phone, nearby=True)
            self.cm.connectPeripheral_options_.assert_not_called()
            self.assertIn("ambiguous", self.link.note)

    def test_cancel_stops_scan_and_discards_late_results(self):
        with patch("existing.paired_names", return_value={"test phone"}):
            self.link.find_saved()
            self.device.stop()
            self.link.centralManager_didDiscoverPeripheral_advertisementData_RSSI_(
                self.cm, self.phone, {}, -45)
            self.assertFalse(self.link.allowed or self.link.candidates or self.link.seen)
            self.cm.stopScan.assert_called_once()
            self.cm.connectPeripheral_options_.assert_not_called()

    def waiting_window(self):
        import preview
        from session import Session
        preview.A.NSApplication.sharedApplication()
        app = preview.Preview.new()
        app.make_window()
        app.session = Session()
        app.session.worker = MagicMock()
        app.session.name, app.session.pin = "BetterMirroring TEST", "0000"
        app.device = self.device
        app.tick_(None)
        self.addCleanup(app.disconnect)
        return app

    @staticmethod
    def picture(app, size=(240, 360)):
        from PIL import Image
        from .test_airplay import encode
        app.session.screen.video(next(encode([Image.new("RGB", size, "red")])))
        app.tick_(None)

    def test_previously_confirmed_link_still_requires_review_when_video_arrives(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        app.phone.subscriber = "A"
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        app.tick_(None)
        self.assertIsNone(app.controls)
        self.assertEqual(app.action.title(), "Disconnect Input")
        self.assertTrue(app.action.isEnabled())
        self.picture(app, (360, 240))
        self.assertIsNone(app.controls)
        self.assertIn("portrait", app.hint.stringValue())
        self.assertIsNone(app.enable_button)
        self.assertFalse(app.canvas.contentFilters())
        self.picture(app)
        self.assertIsNone(app.controls)
        self.assertIn("Test Phone", app.status.stringValue())
        app.enable_button.performClick_(None)
        self.assertTrue(app.controls.valid())
        self.assertEqual(app.status.stringValue(), "Control on")
        self.assertEqual(app.action.title(), "Stop Control")
        self.assertEqual(app.window.firstResponder(), app.canvas)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        app.action.performClick_(None)
        app.tick_(None)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.assertIn("View only", app.status.stringValue())

    def test_reconnect_keeps_only_verified_subscription_and_requires_one_new_click(self):
        from airplay import Screen
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.link.choose(self.phone)
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.picture(app)
        old_button = app.enable_button
        old_button.performClick_(None)
        original = app.controls
        self.assertTrue(original.valid())
        self.assertEqual(app.phone.subscriber, "A")
        app.session.screen.close()
        app.tick_(None)
        self.assertIsNone(app.canvas.image())
        self.assertIsNone(app.controls)
        self.assertIsNone(app.enable_button)
        self.assertIs(app.device, self.device)
        self.assertTrue(self.device.ready())
        self.assertTrue(app.welcome.fields.isHidden())
        app.session.previous_end = "AirPlay video connection closed"
        app.session.screen = Screen()
        app.session.pin = "1111"
        app.tick_(None)
        self.assertIn("Ready to reconnect", app.status.stringValue())
        self.assertEqual(app.welcome.destination.stringValue(), app.session.name)
        self.assertEqual(app.welcome.code.stringValue(), "1111")
        self.picture(app)
        self.assertIsNone(app.controls)
        self.assertIsNot(app.enable_button, old_button)
        app.enableControl_(old_button)
        original.key(0, "a")
        app.canvas.touch(None, "down")
        self.assertIsNone(app.controls)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        app.enable_button.performClick_(None)
        self.assertTrue(app.controls.valid())
        self.assertIs(app.controls.screen, app.session.screen)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        app.controls.key(0, "b")
        self.assertEqual(self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.call_count, 2)
        self.pm.removeAllServices.assert_not_called()

    def test_stream_end_with_queued_input_discards_the_route_instead_of_replaying(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.picture(app)
        app.enable_button.performClick_(None)
        send = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_
        send.return_value = False
        app.controls.key(0, "a")
        self.assertTrue(self.device.pending)
        send.reset_mock()
        app.session.screen.close()
        app.tick_(None)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.assertFalse(self.device.pending)
        self.device.peripheralManagerIsReadyToUpdateSubscribers_(self.pm)
        send.assert_not_called()

    def test_renamed_target_and_late_ambiguity_cannot_bypass_confirmation(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.picture(app)
        first = app.enable_button
        self.assertIn("Test Phone", first.toolTip())
        self.phone.name.return_value = "Renamed"
        first.performClick_(None)
        self.assertIsNone(app.controls)
        self.assertIn("Renamed", app.enable_button.toolTip())
        self.lookup.return_value = [self.phone, self.peer("Another phone", "B")]
        app.enable_button.performClick_(None)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.enable_button)
        self.assertIsNone(app.device)
        self.assertFalse(app.canvas.contentFilters())
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_unselected_subscriber_with_other_phones_requires_explicit_target(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.lookup.return_value = [self.phone, self.peer("Another phone", "B")]
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.picture(app)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.assertEqual(app.existing.title(), "Paired Devices…")
        self.assertFalse(app.existing.isHidden())
        self.assertFalse(app.action.isHidden())
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_no_link_can_open_the_target_picker_without_losing_video(self):
        import preview
        self.lookup.return_value = []
        app = self.waiting_window()
        self.picture(app)
        with patch.object(preview.A, "NSAlert") as alerts, patch.object(self.cb, "CBCentralManager"):
            app.existing_(None)
            sheet = alerts.new.return_value
            sheet.addButtonWithTitle_.assert_any_call("Paired Devices…")
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            choose(preview.A.NSAlertThirdButtonReturn)
            self.assertIsNotNone(app.welcome.picker.timer)
            app.welcome.picker.reset()
        self.assertTrue(app.session.screen.usable())
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_live_picture_waits_for_both_inputs_and_selected_link(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.picture(app)
        self.link.choose(self.phone)
        self.subscribe(KEYBOARD)
        app.tick_(None)
        self.assertIsNone(app.controls)
        app.canvas.touch(None, "down")
        self.assertIn("Waiting for Bluetooth", app.notice)
        self.subscribe(TOUCH)
        app.tick_(None)
        self.assertIsNone(app.controls)
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        app.tick_(None)
        self.assertIsNone(app.controls)
        app.enable_button.performClick_(None)
        self.assertTrue(app.controls.valid())
        self.assertEqual(app.notice, "")
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        app.session.screen.updated -= 80
        app.tick_(None)
        self.picture(app)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)

    def test_stop_waiting_cancels_automatic_start(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        app.tick_(None)
        app.action.performClick_(None)
        self.picture(app)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_direct_subscription_cannot_override_the_picker(self):
        import preview
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.picture(app)
        with patch.object(preview.A, "NSAlert") as alert:
            app.existing_(None)
            sheet = alert.new.return_value
            picker, = sheet.setAccessoryView_.call_args.args
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            picker.selectItemAtIndex_(1)
            other = self.peer("Test Phone", "B")
            self.subscribe(KEYBOARD, other)
            self.subscribe(TOUCH, other)
            window = app.window
            app.window = MagicMock(wraps=window)
            app.window.attachedSheet.return_value = sheet
            app.tick_(None)
            self.assertIsNone(app.controls)
            app.window = window
            choose(preview.A.NSAlertFirstButtonReturn)
        app.tick_(None)
        self.assertIsNone(app.controls)
        self.assertIsNone(app.device)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_picker_uses_a_live_connection_only_after_confirmation(self):
        import preview
        app = self.waiting_window()
        self.link.check(1)
        with patch.object(preview.A, "NSAlert") as alert:
            app.existing_(None)
            sheet = alert.new.return_value
            picker, = sheet.setAccessoryView_.call_args.args
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            choose(preview.A.NSAlertFirstButtonReturn)
            self.cm.connectPeripheral_options_.assert_not_called()
            # Each sheet completion can only authorize one choice.
            app.existing_(None)
            picker, = sheet.setAccessoryView_.call_args.args
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            picker.selectItemAtIndex_(1)
            choose(preview.A.NSAlertFirstButtonReturn)
            self.cm.connectPeripheral_options_.assert_called_once_with(self.phone, None)

    def test_exact_live_subscriptions_recover_a_missed_callback_and_require_confirmation(self):
        from digitizer import TOUCH
        from reports import KEYBOARD
        app = self.waiting_window()
        self.link.choose(self.phone)
        other = self.peer("Test Phone", "B")
        self.subscribe(TOUCH, other)
        self.assertIsNone(self.device.error)
        chars = self.device.inputs = {KEYBOARD: MagicMock(), TOUCH: MagicMock()}
        chars[KEYBOARD].subscribedCentrals.return_value = [self.phone]
        chars[TOUCH].subscribedCentrals.return_value = [other]
        self.picture(app)
        self.assertFalse(app.pair_tip.isHidden())
        self.assertIn("selected iPhone", app.pair_tip.stringValue())
        self.assertIn("selected iPhone", self.device.progress())
        self.assertFalse(self.device.ready())
        self.assertFalse(self.link.input_attached)
        app.canvas.touch(None, "down")
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        chars[TOUCH].subscribedCentrals.return_value = [other, self.phone]
        self.device.next_check = 0
        app.tick_(None)
        self.assertTrue(self.device.ready())
        self.assertTrue(self.link.input_attached)
        self.assertTrue(app.pair_tip.isHidden())
        self.assertIsNone(app.controls)
        app.enable_button.performClick_(None)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        self.assertEqual(app.phone.subscriber, "A")
        app.controls.contact("down", (55, 100), (110, 200))
        app.controls.contact("up", (55, 100), (110, 200))
        reports = self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.call_args_list
        self.assertTrue(reports)
        self.assertTrue(all(call.args[2] == [self.phone] for call in reports))

    def test_stalled_target_retries_only_that_link_while_video_stays_live(self):
        import AppKit
        app = self.waiting_window()
        self.link.choose(self.phone)
        self.link.centralManager_didConnectPeripheral_(self.cm, self.phone)
        app.pairing_since = time.monotonic() - 12
        self.picture(app)
        video = app.session
        self.assertEqual(app.existing.title(), "Fix Control…")
        self.assertIsNone(app.controls)
        with patch("preview.A.NSAlert") as alerts, patch.object(self.cb, "CBPeripheralManager"):
            app.existing.performClick_(None)
            _, answer = alerts.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            answer(AppKit.NSAlertFirstButtonReturn)
        self.assertIs(app.session, video)
        self.assertIsNot(app.device, self.device)
        self.assertIs(app.device.link.target, self.phone)
        self.assertFalse(app.device.ready())
        self.assertIsNone(app.controls)
        self.assertTrue(video.screen.usable())
        self.cm.cancelPeripheralConnection_.assert_not_called()
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_ending_receiver_cancels_only_its_own_sheet_and_discards_late_result(self):
        import AppKit
        app = self.waiting_window()
        with patch("preview.A.NSAlert") as alerts:
            app.existing_(None)
            sheet = alerts.new.return_value
            picker, = sheet.setAccessoryView_.call_args.args
            picker.selectItemAtIndex_(1)
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            real = app.window
            app.window = MagicMock(wraps=real)
            app.window.attachedSheet.return_value = sheet.window()
            app.session.worker.is_alive.return_value = False
            app.tick_(None)
            app.window.endSheet_returnCode_.assert_called_once_with(sheet.window(), AppKit.NSAlertSecondButtonReturn)
            choose(AppKit.NSAlertFirstButtonReturn)
            self.assertIsNone(app.session_sheet)
            self.assertIsNone(app.device)
            self.assertIsNone(app.session)
            self.cm.connectPeripheral_options_.assert_not_called()
            app.window = real

    def test_pair_new_phone_on_existing_service_and_keep_first_route(self):
        from peripheral import Peripheral
        from reports import KEYBOARD
        from digitizer import TOUCH
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.device.finish_pairing()
        new = Peripheral.new()
        new.start(sharing=self.device)
        self.addCleanup(new.stop)
        self.pm.startAdvertising_.assert_called_once()
        self.assertFalse(new.ready())
        self.subscribe(KEYBOARD)
        self.assertIsNone(new.peer)
        other = self.peer("Other", "B")
        self.subscribe(KEYBOARD, other)
        self.subscribe(TOUCH, other)
        self.assertTrue(new.ready())
        self.assertTrue(self.device.ready())
        self.assertEqual(new.peer, other)
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        new.finish_pairing()
        self.device.stop()
        self.assertTrue(new.ready())
        self.pm.removeAllServices.assert_not_called()

    def test_pairing_ignores_existing_subscribers_and_rejects_competing_phones(self):
        from peripheral import Peripheral
        from reports import KEYBOARD
        from digitizer import TOUCH
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        existing = self.peer("Already subscribed", "X")
        self.device.inputs = {KEYBOARD: MagicMock(), TOUCH: MagicMock()}
        self.device.inputs[KEYBOARD].subscribedCentrals.return_value = [existing]
        new = Peripheral.new()
        new.start(sharing=self.device)
        blocked = Peripheral.new()
        blocked.start(sharing=self.device)
        self.assertTrue(blocked.error)
        self.subscribe(KEYBOARD, existing)
        self.assertIsNone(new.peer)
        self.subscribe(KEYBOARD, self.peer("Other", "B"))
        self.subscribe(TOUCH, self.peer("Other", "C"))
        self.assertIsNotNone(new.error)
        self.assertFalse(new.ready())
        self.assertTrue(self.device.ready())
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        self.pm.removeAllServices.assert_not_called()

    def test_shared_pairing_ignores_a_third_saved_phone_without_claiming_its_route(self):
        from peripheral import Peripheral
        from reports import KEYBOARD
        from digitizer import TOUCH
        self.subscribe(KEYBOARD)
        self.subscribe(TOUCH)
        self.device.finish_pairing()
        new = Peripheral.new()
        new.pairing_filter = lambda key: key not in ("A", "other-saved")
        new.start(sharing=self.device)
        self.addCleanup(new.stop)
        saved = self.peer("Other saved", "other-saved")
        for kind in (KEYBOARD, TOUCH):
            self.subscribe(kind, saved)
        self.assertNotIn("other-saved", self.device.routes)
        self.assertIsNone(new.peer)
        self.pm.stopAdvertising.assert_not_called()
        self.assertTrue(self.device.ready())
        second = self.peer("Second", "B")
        self.subscribe(KEYBOARD, second)
        self.subscribe(TOUCH, second)
        self.assertTrue(new.ready())
        self.assertIs(new.peer, second)
        self.assertTrue(self.device.ready())
        self.assertEqual(set(self.device.routes), {"A", "B"})
        self.pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
