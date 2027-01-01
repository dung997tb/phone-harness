"""Isolated receiver sockets and offscreen multi-phone windows. No radio or mDNS."""
from importlib.util import find_spec
import asyncio
import socket
import sys
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image

from . import ROOT
from .test_airplay import encode

sys.path.insert(0, str(ROOT / "mac"))
from session import Controls, Session


if sys.platform == "darwin" and find_spec("AppKit"):
    import AppKit as A

    class OffscreenBoardWindow(A.NSWindow):
        close_requests = 0

        def isKeyWindow(self):
            return True

        def performClose_(self, sender):
            self.close_requests += 1


def tab_shortcuts(test):
    """Exercise AppKit menu matching offscreen, without posting system events."""
    import preview
    test.addCleanup(A.NSApp.setMainMenu_, A.NSApp.mainMenu())
    preview.menu(test.board)
    bar = A.NSApp.mainMenu()
    # The offscreen test window isn't in the app's key-window responder chain.
    bar.itemWithTitle_("File").submenu().itemWithTitle_("Close Window").setTarget_(test.window)

    def press(text, code, flags=A.NSEventModifierFlagCommand):
        event = A.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            A.NSEventTypeKeyDown, (0, 0), flags, time.monotonic(), test.window.windowNumber(),
            None, text, text, False, code)
        test.assertTrue(bar.performKeyEquivalent_(event))

    return press


def picture(color):
    return next(encode([Image.new("RGB", (240, 480), color)]))


class ReceiverTests(unittest.TestCase):
    def test_stream_end_republishes_same_receiver_until_explicit_stop(self):
        from pathlib import Path

        def wait_for(predicate):
            end = time.monotonic() + 8
            while not predicate() and time.monotonic() < end:
                time.sleep(.01)
            self.assertTrue(predicate(), session.error)

        async def stream(rx):
            rx.on_session(None)
            rx.on_video(picture("blue"))

        session = Session()
        with patch("airplay.route", return_value="127.0.0.1"), patch("stream.Announcement") as advert:
            advert.return_value.start = AsyncMock()
            advert.return_value.stop = AsyncMock()
            session.worker.start()
            try:
                wait_for(lambda: session.pin)
                original = session.receiver
                screen = session.screen
                state = Path(session._state_path)
                self.assertTrue(state.exists())
                asyncio.run_coroutine_threadsafe(stream(original), session.loop).result(2)
                self.assertTrue(screen.usable())
                session.loop.call_soon_threadsafe(original.on_end, None)
                wait_for(lambda: session.receiver is not original and session.pin)
                new = session.receiver
                self.assertFalse(original._server.is_serving())
                self.assertTrue(new._server.is_serving())
                self.assertIsNone(screen.frame)
                self.assertIsNot(session.screen, screen)
                self.assertFalse(session.screen.usable())
                self.assertIn("AirPlay video connection closed", session.previous_end)
                self.assertEqual(new.name, original.name)
                self.assertEqual(new.device_id, original.device_id)
                self.assertEqual(new.info_plist()["pk"], original.info_plist()["pk"])
                self.assertEqual(advert.return_value.start.await_count, 2)
                self.assertEqual(advert.return_value.stop.await_count, 1)
                with socket.create_connection(("127.0.0.1", new.port), timeout=2) as probe:
                    probe.sendall(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
                    self.assertIn(b"200 OK", probe.recv(1024))
                wait_for(lambda: not new._control_tasks)
                self.assertFalse(session.screen.ended.is_set())
                asyncio.run_coroutine_threadsafe(stream(new), session.loop).result(2)
                self.assertTrue(session.screen.usable())
                screen.close()
                self.assertTrue(session.screen.usable())
            finally:
                session.stop()
            self.assertFalse(session.worker.is_alive())
            self.assertFalse(state.exists())
            self.assertEqual(advert.return_value.start.await_count, 2)
            self.assertEqual(advert.return_value.stop.await_count, 2)

    def test_independent_listeners_frames_and_shutdown(self):
        first, second = Session(), Session()
        with patch("airplay.route", return_value="127.0.0.1"), patch("stream.Announcement") as advert:
            advert.return_value.start = AsyncMock()
            advert.return_value.stop = AsyncMock()
            for session in (first, second):
                session.worker.start()
                self.addCleanup(session.stop)
            deadline = time.monotonic() + 6
            while not (first.pin and second.pin) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(first.pin and second.pin)
            self.assertNotEqual(first.receiver.port, second.receiver.port)
            self.assertNotEqual(first.receiver.device_id, second.receiver.device_id)
            for session, color in ((first, "red"), (second, "blue")):
                sock = socket.create_connection(("127.0.0.1", session.receiver.port), timeout=2)
                self.addCleanup(sock.close)
                sock.sendall(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
                self.assertIn(b"RTSP/1.0 200 OK", sock.recv(1024))
                async def deliver(rx, frame):
                    rx.on_session(None)
                    rx.on_video(frame)
                asyncio.run_coroutine_threadsafe(deliver(session.receiver, picture(color)), session.loop).result(2)
                self.assertTrue(session.screen.usable())
                with socket.create_connection(("127.0.0.1", session.receiver.port), timeout=2) as probe:
                    probe.sendall(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
                    self.assertIn(b"RTSP/1.0 200 OK", probe.recv(1024))
                session.worker.join(.1)
                self.assertTrue(session.screen.usable())
                self.assertIsNone(session.receiver.end_reason)
            self.assertIsNot(first.screen.frame, second.screen.frame)
            first.stop()
            self.assertFalse(first.worker.is_alive())
            self.assertTrue(second.worker.is_alive())
            self.assertTrue(second.screen.usable())
            self.assertTrue(second.receiver._server.is_serving())
            second.stop()


@unittest.skipUnless(sys.platform == "darwin" and find_spec("AppKit") and find_spec("CoreBluetooth"),
                     "macOS dashboard needs PyObjC")
class DashboardTests(unittest.TestCase):
    def setUp(self):
        import preview
        from dashboard import Dashboard
        self.a = preview.A
        self.a.NSApplication.sharedApplication()
        self.first = preview.Preview.new()
        with patch.object(preview.A, "NSWindow", OffscreenBoardWindow):
            self.first.make_window()
        self.board = Dashboard.new()
        self.board.build(self.first)
        self.addCleanup(self.first.applicationWillTerminate_, None)
        self.window = self.first.window
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.board.plus.isHidden())
        self.start(self.first, "A123", "red")

    def start(self, pane, suffix, color):
        session = Session()
        session.name, session.pin = "BetterMirroring " + suffix, "0000"
        session.worker = MagicMock()
        with patch("preview.Session", return_value=session):
            pane.welcome.start.performClick_(None)
        session.screen.video(picture(color))
        pane.tick_(None)
        return session

    def add_second(self):
        self.board.addLocal_(None)
        second = self.board.current
        self.assertIsNot(second, self.first)
        self.assertEqual(second.welcome.start.title(), "Connect")
        self.assertTrue(self.first.session.screen.usable())
        self.start(second, "B456", "blue")
        self.first.tick_(None)
        self.assertFalse(self.first.action.isHidden())
        self.assertEqual(self.first.action.title(), "Pair for Control")
        self.assertEqual(second.existing.title(), "Paired Devices…")
        return second

    def test_grid_and_tabs_survive_ending_one_session(self):
        from .test_mac_preview import MacTests
        from preview_ui import apply_appearance
        board = self.board
        second = self.add_second()
        board.toggle.performClick_(None)
        self.assertTrue(board.in_grid)
        for theme in (1, 2):
            apply_appearance(theme)
            for size in (self.window.contentMinSize(), (820, 760)):
                self.window.setContentSize_(size)
                board.layout()
                self.assertFalse(self.a.NSIntersectsRect(self.first.tile.card.frame(), second.tile.card.frame()))
                right = self.a.NSMaxX(board.strip.frame())
                for button in (board.settings_button, board.directory, board.toggle, board.plus):
                    self.assertGreater(button.frame().origin.x, right)
                    right = self.a.NSMaxX(button.frame())
                    MacTests().assert_button_clickable(board.root, button)
                for pane in board.panes:
                    self.assertEqual(pane.tile.canvas.image(), pane.canvas.image())
                    self.assertTrue(pane.view.isHidden())
                    self.assertEqual(pane.tile.status.stringValue(), "View only")
                    self.assertIsInstance(pane.tile.heading, self.a.NSTextField)
                    self.assertEqual(pane.tile.heading.stringValue(), pane.session.name.split()[-1])
                    self.assertFalse(pane.tile.heading.isEditable())
                    for button in (pane.tile.tab, pane.tile.close):
                        MacTests().assert_button_clickable(board.root, button)
        for target in (self.first, second, self.first):
            target.tile.tab.performClick_(None)
            self.assertTrue(board.in_grid)
            self.assertEqual(board.toggle.state(), 1)
            self.assertEqual(board.toggle.accessibilityValue(), 1)
            self.assertIs(board.current, target)
            self.assertEqual(target.tile.tab.accessibilityValue(), 1)
            self.assertFalse(board.grid.isHidden())
            self.assertTrue(all(p.view.isHidden() for p in board.panes))
        board.toggle.performClick_(None)
        self.assertFalse(board.in_grid)
        self.assertEqual(board.toggle.accessibilityValue(), 0)
        self.assertFalse(self.first.view.isHidden())
        self.assertEqual(board.current, self.first)
        self.first.stop_button.performClick_(None)
        self.first.session.worker.is_alive.return_value = False
        self.first.tick_(None)
        self.assertIsNone(self.first.session)
        self.assertTrue(second.session.screen.usable())
        self.assertFalse(second.session.stopping)
        board.current.tile.close.performClick_(None)
        self.assertEqual(board.panes, [second])
        second.tick_(None)
        self.assertEqual(second.existing.title(), "Paired Devices…")

    def test_grid_survives_setup_devices_and_removal_of_selected_tab(self):
        board = self.board
        board.toggle.performClick_(None)
        with patch("cloud_ui.background"):
            board.plus.performClick_(None)
            board.chooser.new_local.performClick_(None)
        setup = board.current
        self.assertTrue(board.in_grid)
        self.assertIn("Expand to set up", setup.tile.empty.stringValue())
        self.assertTrue(setup.view.isHidden())
        board.directory.performClick_(None)
        board.listing.open_phone(self.first.phone, self.first)
        self.assertTrue(board.in_grid)
        self.assertIs(board.current, self.first)
        setup.tile.tab.performClick_(None)
        setup.tile.close.performClick_(None)
        self.assertTrue(board.in_grid)
        self.assertEqual(board.panes, [self.first])
        self.assertIs(board.current, self.first)
        self.assertTrue(self.first.view.isHidden())
        board.toggle.performClick_(None)
        self.assertFalse(self.first.view.isHidden())

    def test_tab_shortcuts_select_and_close_only_the_active_grid_tab(self):
        board, first = self.board, self.first
        second, third = board.new_tab(), board.new_tab()
        board.toggle_(None)
        press = tab_shortcuts(self)
        cmd, shift, ctrl = (A.NSEventModifierFlagCommand, A.NSEventModifierFlagShift,
                            A.NSEventModifierFlagControl)
        for text, code, flags, expected in [
                ("1", 18, cmd, first), ("9", 25, cmd, third), ("{", 33, cmd | shift, second),
                ("}", 30, cmd | shift, third), (A.NSTabCharacter, 48, ctrl, first),
                (A.NSBackTabCharacter, 48, ctrl | shift, third), ("2", 19, cmd, second)]:
            press(text, code, flags)
            self.assertIs(board.current, expected)
        press("w", 13)
        self.assertEqual(board.panes, [first, third])
        self.assertIs(board.current, third)
        self.assertTrue(board.in_grid)
        self.assertFalse(first.session.stopping)
        self.assertEqual(self.window.close_requests, 0)
        press("W", 13, cmd | shift)
        self.assertEqual(self.window.close_requests, 1)
        self.assertEqual(board.panes, [first, third])

    def test_command_w_respects_sheets_overlays_and_live_close_confirmation(self):
        from preview_ui import SettingsSheet
        second = self.add_second()
        board = self.board
        press = tab_shortcuts(self)
        with patch("cloud_ui.background"):
            press("t", 17)
            self.assertFalse(board.chooser.isHidden())
            press("w", 13)
            self.assertTrue(board.chooser.isHidden())
        board.devices_(None)
        press("w", 13)
        self.assertTrue(board.listing.isHidden())
        with patch("dashboard.A.NSAlert") as alerts:
            with patch.object(board, "window") as window:
                window.attachedSheet.return_value = MagicMock()
                press("w", 13)
                settings = window.attachedSheet.return_value = MagicMock(spec=SettingsSheet)
                press("w", 13)
                settings.cancelOperation_.assert_called_once()
                alerts.new.assert_not_called()
            for result in (A.NSAlertSecondButtonReturn, A.NSAlertFirstButtonReturn):
                press("w", 13)
                alert = alerts.new.return_value
                self.assertEqual(alert.setMessageText_.call_args.args, ("Close BetterMirroring B456?",))
                alert.beginSheetModalForWindow_completionHandler_.call_args.args[1](result)
                self.assertEqual(second.session.stopping, result == A.NSAlertFirstButtonReturn)
            second.session.worker.is_alive.return_value = False
            second.tick_(None)
        self.assertEqual(board.panes, [self.first])
        self.assertFalse(self.first.session.stopping)
        self.assertEqual(self.window.close_requests, 0)
        self.first.idle()
        press("w", 13)
        self.assertEqual(self.window.close_requests, 1)

    def test_close_inactive_tab_requires_confirmation_and_leaves_current_receiver(self):
        second = self.add_second()
        first = self.first
        self.assertEqual(first.tile.tab.accessibilityValue(), 0)
        self.assertEqual(second.tile.tab.accessibilityValue(), 1)
        self.assertEqual(first.tile.close.accessibilityLabel(), "Close receiver A123")
        with patch("dashboard.A.NSAlert") as alerts:
            first.tile.close.performClick_(None)
            _, respond = alerts.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            respond(self.a.NSAlertSecondButtonReturn)
            self.assertFalse(first.session.stopping)
            first.tile.close.performClick_(None)
            _, respond = alerts.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            respond(self.a.NSAlertFirstButtonReturn)
            first.session.worker.is_alive.return_value = False
            first.tick_(None)
        self.assertEqual(self.board.panes, [second])
        self.assertTrue(second.session.screen.usable())
        self.assertIs(self.board.current, second)

    def test_reload_recovers_receivers_and_selection_without_restoring_control(self):
        self.first.idle()
        first, second = Session(), Session()
        first.worker, second.worker = MagicMock(), MagicMock()
        first.pin, second.pin = "0000", "1111"
        with patch("preview.Session", side_effect=[first, second]), patch("preview.Peripheral") as radio:
            self.board.restore("2:g:A123,-,B456")
            radio.new.assert_not_called()
        self.assertTrue(self.board.in_grid)
        self.assertIs(self.board.current, self.board.panes[2])
        self.assertIsNone(self.board.panes[1].session)
        for tab, code in zip((self.first, self.board.current), ("A123", "B456")):
            tab.session.worker.start.assert_called_once()
            self.assertIsNone(tab.controls)
            self.assertIsNone(tab.last)
            self.assertIn(code, tab.welcome.guide.stringValue())
            self.assertEqual(tab.status.stringValue(), "Waiting for iPhone")

    def test_reconnect_clears_old_confirmation_even_if_video_returns_between_ticks(self):
        from airplay import Screen
        tab = self.first
        old = tab.device = MagicMock(error=None, link=None)
        old.peer.identifier.return_value = "A"
        tab.tick_(None)
        previous = tab.enable_button
        tab.session.screen.close()
        tab.session.screen = Screen()
        tab.session.screen.video(picture("green"))
        tab.enableControl_(previous)
        self.assertIsNone(tab.controls)
        self.assertIsNone(tab.enable_button)
        self.assertIsNone(tab.device)
        old.stop.assert_called_once()
        old.send.assert_not_called()
        self.assertTrue(tab.session.screen.usable())
        self.assertIs(tab.video_screen, tab.session.screen)

    def test_unexpected_end_displays_the_observed_event_until_reconnect(self):
        first = self.first
        from datetime import datetime, timezone
        ended = datetime(2026, 10, 13, 1, 2, 3, tzinfo=timezone.utc)
        first.session.receiver = MagicMock(end_reason="AirPlay video connection closed", audio=None, ended_at=ended)
        first.session.worker.is_alive.return_value = False
        first.tick_(None)
        self.assertIsNone(first.session)
        self.assertFalse(first.details_button.isHidden())
        with patch("preview.A.NSAlert") as alerts:
            first.details_button.performClick_(None)
            sheet = alerts.new.return_value
            sheet.setMessageText_.assert_called_once_with("Last connection")
            text, = sheet.setInformativeText_.call_args.args
            self.assertIn("AirPlay video connection closed", text)
            self.assertIn("A123 · 2026-10-13 01:02:03 UTC", text)
            self.assertNotIn("0000", text)
            self.assertIn("video frames", text)
        self.assertEqual(first.welcome.start.title(), "Connect")
        self.assertIn("Screen Mirroring", first.welcome.detail.stringValue())

    def test_setup_close_and_view_only_grid_click_send_nothing(self):
        board = self.board
        board.addLocal_(None)
        board.addLocal_(None)
        self.assertEqual(len(board.panes), 2)
        board.current.tile.close.performClick_(None)
        self.assertEqual(board.panes, [self.first])
        second = self.add_second()
        self.first.device = MagicMock(error=None, link=None)
        self.first.enable_control()
        board.toggle.performClick_(None)
        second.tile.canvas.mouseDown_(None)
        self.assertIs(board.current, second)
        self.assertTrue(board.in_grid)
        self.assertTrue(second.view.isHidden())
        self.first.device.send.assert_not_called()

    def test_enable_control_stays_in_footer_and_never_forwards_the_click(self):
        from .test_mac_preview import MacTests
        import preview_ui as ui
        pane = self.first
        self.assertIsNone(pane.enable_button)
        self.assertFalse(pane.canvas.contentFilters())
        device = pane.device = MagicMock(error=None, link=None)
        device.peer.identifier.return_value = "012345ABCDEF"
        pane.tick_(None)
        enable = pane.enable_button
        self.assertEqual(enable.title(), "Enable Control")
        self.assertIn("ABCDEF", pane.status.stringValue())
        self.assertIn("A123", enable.accessibilityHelp())
        self.assertFalse(pane.canvas.contentFilters())
        self.assertFalse(pane.tile.canvas.contentFilters())
        self.assertIs(enable.superview(), pane.actions)
        self.addCleanup(self.a.NSApp.setAppearance_, self.a.NSApp.appearance())
        for theme in (1, 2):
            ui.apply_appearance(theme)
            for size in (self.window.contentMinSize(), (414, 842), (870, 538)):
                self.window.setContentSize_(size)
                self.board.layout()
                MacTests().assert_button_clickable(self.board.root, enable)
                MacTests().assert_button_clickable(self.board.root, pane.action)
                self.assertFalse(self.a.NSIntersectsRect(enable.frame(), pane.action.frame()))
                button = enable.convertRect_toView_(enable.bounds(), pane.view)
                self.assertLessEqual(self.a.NSMaxY(button), self.a.NSMinY(pane.canvas.frame()))
                self.assertFalse(pane.verify.isHidden())
                self.assertLessEqual(pane.verify.intrinsicContentSize().width, pane.verify.bounds().size.width)
                self.assertFalse(self.a.NSIntersectsRect(pane.verify.frame(), pane.actions.frame()))
        self.board.toggle.performClick_(None)
        pane.enableControl_(enable)
        self.assertIsNone(pane.controls)
        pane.tile.canvas.mouseDown_(None)
        self.assertTrue(self.board.in_grid)
        self.assertIn("Expand to enable", pane.tile.status.stringValue())
        self.board.toggle.performClick_(None)
        self.assertFalse(self.board.in_grid)
        self.assertIsNone(pane.controls)
        pane.enable_button.performClick_(None)
        self.assertTrue(pane.controls.valid())
        self.assertIsNone(pane.enable_button)
        self.assertFalse(pane.canvas.contentFilters())
        self.assertEqual(self.window.firstResponder(), pane.canvas)
        self.assertFalse(pane.home.isHidden())
        device.send.assert_not_called()

    def test_old_footer_button_cannot_enable_replacement_device_or_receiver(self):
        pane = self.first
        old = pane.device = MagicMock(error=None, link=None)
        old.peer.identifier.return_value = "original"
        pane.tick_(None)
        enable = pane.enable_button
        old.peer.identifier.return_value = "different"
        pane.enableControl_(enable)
        self.assertIsNone(pane.controls)
        self.assertIsNot(pane.enable_button, enable)
        self.assertIn("ferent", pane.status.stringValue())
        previous = pane.enable_button
        pane.session.worker.is_alive.return_value = False
        pane.tick_(None)
        self.start(pane, "D555", "black")
        current = pane.device = MagicMock(error=None, link=None)
        current.peer.identifier.return_value = "different"
        pane.tick_(None)
        pane.enableControl_(previous)
        self.assertIsNone(pane.controls)
        self.assertIn("D555", pane.verify.stringValue())
        current.ready.return_value = False
        pane.enable_button.performClick_(None)
        self.assertIsNone(pane.controls)
        self.assertIsNone(pane.enable_button)
        self.assertFalse(pane.canvas.contentFilters())
        old.send.assert_not_called()
        current.send.assert_not_called()

    def test_one_click_per_target_then_send_to_distinct_phones(self):
        from existing import CB, ExistingLink
        from digitizer import TOUCH
        from reports import KEYBOARD

        def reserve(name):
            peer = MagicMock()
            peer.name.return_value = name
            peer.identifier.return_value = name
            link = ExistingLink.new()
            with patch.object(CB, "CBCentralManager"):
                link.start()
            link.manager.state.return_value = CB.CBManagerStatePoweredOn
            link.manager.retrieveConnectedPeripheralsWithServices_.return_value = [peer]
            self.assertTrue(link.reserve(peer))
            return link

        first = self.first
        a, b = reserve("Studio iPhone"), reserve("Other iPhone")
        with patch.object(CB, "CBPeripheralManager") as factory:
            first.use_target(a)
            publisher = first.device
            manager = publisher.manager
            manager.state.return_value = CB.CBManagerStatePoweredOn
            publisher.peripheralManagerDidUpdateState_(manager)
            publisher.peripheralManager_didAddService_error_(manager, publisher.service, None)

            def subscribe(pane, link):
                link.centralManager_didConnectPeripheral_(link.manager, link.target)
                for kind in (KEYBOARD, TOUCH):
                    publisher.peripheralManager_central_didSubscribeToCharacteristic_(
                        manager, link.target, publisher.inputs[kind])
                pane.tick_(None)

            subscribe(first, a)
            self.assertIsNone(first.controls)
            self.assertIn("Studio iPhone", first.enable_button.toolTip())
            first.enable_button.performClick_(None)
            self.assertTrue(first.controls.valid())
            second = self.add_second_with_control()
            second.use_target(b)
            subscribe(second, b)
            factory.alloc.assert_called_once()
        self.assertIsNone(second.controls)
        self.assertTrue(first.controls.valid())
        self.assertTrue(second.existing.isHidden())
        self.assertEqual(second.enable_button.title(), "Enable Control")
        self.assertIn("Other iPhone", second.status.stringValue())
        self.assertIn("B456", second.verify.stringValue())
        with patch("preview.A.NSAlert") as alerts:
            second.enable_button.performClick_(None)
            alerts.new.assert_not_called()
        self.assertTrue(second.controls.valid())
        self.board.toggle.performClick_(None)
        send = manager.updateValue_forCharacteristic_onSubscribedCentrals_
        send.assert_not_called()
        for pane, target in ((second, b.target), (first, a.target)):
            canvas = pane.tile.canvas
            w, h = canvas.bounds().size
            event = MagicMock()
            event.locationInWindow.return_value = canvas.convertPoint_toView_((w / 2, h / 2), None)
            canvas.mouseDown_(event)
            self.assertTrue(self.board.in_grid)
            self.assertIs(self.board.current, pane)
            self.assertTrue(pane.tile.header.selected)
            self.assertEqual(pane.tile.tab.accessibilityValue(), 1)
            canvas.mouseUp_(event)
            self.assertGreaterEqual(send.call_count, 2)
            self.assertTrue(all(call.args[2] == [target] for call in send.call_args_list))
            send.reset_mock()
        self.board.toggle.performClick_(None)
        self.assertIs(self.board.current, first)
        self.assertFalse(first.view.isHidden())
        self.assertTrue(second.view.isHidden())
        send.assert_not_called()
        first.stopSession_(None)
        self.assertTrue(second.controls.valid())
        manager.removeAllServices.assert_not_called()

    def add_second_with_control(self):
        self.board.addLocal_(None)
        second = self.board.current
        self.start(second, "B456", "blue")
        self.first.tick_(None)
        return second

    def test_title_hover_reveals_home_without_selecting_or_sending(self):
        from preview_ui import apply_appearance
        board, first, second = self.board, self.first, self.add_second()
        first.device = MagicMock(error=None, link=None)
        first.controls = Controls(first.device, first.session.screen, first.last)
        self.window.setContentSize_((382, 480))
        board.toggle.performClick_(None)
        home = first.tile.home
        self.assertIsNone(second.tile.home)
        self.assertIn("Home Screen", home.toolTip())
        self.assertEqual(home.title(), "Home\nA123")
        self.assertIsNotNone(home.image())
        home.updateTrackingAreas()
        self.assertIn(home.tracking, home.trackingAreas())

        def pixels():
            card = first.tile.card
            bounds = home.frame()
            rep = card.bitmapImageRepForCachingDisplayInRect_(bounds)
            card.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
            return bytes(rep.representationUsingType_properties_(self.a.NSBitmapImageFileTypePNG, {}))

        for theme in (1, 2):
            apply_appearance(theme)
            original = pixels()
            frame = home.frame()
            home.mouseEntered_(None)
            self.assertNotEqual(pixels(), original)
            self.assertEqual(home.frame(), frame)
            home.setEnabled_(False)
            self.assertEqual(pixels(), original)
            home.setEnabled_(True)
            home.mouseExited_(None)
            self.assertEqual(pixels(), original)
        self.assertIs(board.current, second)
        first.device.send.assert_not_called()

    def test_card_hover_reveals_local_home_and_menu_without_moving_video(self):
        from .test_mac_preview import MacTests
        from preview_ui import apply_appearance
        board, first, second = self.board, self.first, self.add_second()
        first.device = MagicMock(error=None, link=None)
        first.controls = Controls(first.device, first.session.screen, first.last)
        board.toggle_(None)
        tile = first.tile
        tile.card.updateTrackingAreas()
        self.assertIn(tile.card.tracking, tile.card.trackingAreas())
        second.tile.card.mouseEntered_(None)
        self.assertIsNone(second.tile.footer_home)
        self.assertFalse(second.tile.status.isHidden())
        self.assertEqual(second.tile.status.stringValue(), "View only")
        second.tile.card.mouseExited_(None)
        for theme, size in ((1, (382, 480)), (2, (820, 680))):
            apply_appearance(theme)
            self.window.setContentSize_(size)
            board.layout()
            original = tile.canvas.frame(), tile.heading.frame(), tile.tools.frame()
            self.assertTrue(tile.footer_home.isHidden())
            tile.card.mouseEntered_(None)
            self.assertEqual(tile.tools.imagePosition(), A.NSImageLeft)
            self.assertEqual(tile.tools.title(), "Menu")
            self.assertGreater(tile.tools.frame().size.width, original[2].size.width)
            self.assertLess(A.NSMaxX(tile.tools.frame()), tile.heading.frame().origin.x)
            self.assertTrue(tile.status.isHidden())
            self.assertFalse(tile.footer_home.isHidden())
            self.assertEqual(tile.footer_home.accessibilityLabel(), "Home on A123")
            self.assertLess(A.NSMaxY(tile.footer_home.frame()), tile.canvas.frame().origin.y)
            self.assertEqual(tile.canvas.frame(), original[0])
            for button in (tile.tools, tile.home, tile.footer_home):
                MacTests().assert_button_clickable(board.root, button)
            tile.card.mouseExited_(None)
            self.assertFalse(tile.status.isHidden())
            self.assertTrue(tile.footer_home.isHidden())
            self.assertEqual(tile.tools.imagePosition(), A.NSImageOnly)
            self.assertEqual((tile.canvas.frame(), tile.heading.frame(), tile.tools.frame()), original)
        self.assertIs(board.current, second)
        first.device.send.assert_not_called()
        with patch.object(first.controls, "shortcut") as shortcut:
            board.cardHome_(tile.footer_home)
            shortcut.assert_not_called()
            tile.card.mouseEntered_(None)
            tile.footer_home.performClick_(None)
            shortcut.assert_called_once_with("cmd+h")
        self.assertIs(board.current, first)
        self.assertTrue(board.in_grid)
        old = tile.footer_home
        first.controls = None
        board.cardHome_(old)
        board.layout()
        self.assertIsNone(tile.footer_home)
        self.assertFalse(tile.status.isHidden())
        board.toggle_(None)
        self.assertFalse(tile.card.hover)
        first.device.send.assert_not_called()

    def test_title_home_requires_the_same_live_verified_local_route(self):
        from .test_mac_preview import MacTests
        board, first, second = self.board, self.first, self.add_second()
        board.toggle.performClick_(None)
        self.assertIsNone(first.tile.home)
        self.assertIn("Enable control", first.tile.heading.toolTip())
        for pane in (first, second):
            pane.device = MagicMock(error=None, link=None)
            pane.controls = Controls(pane.device, pane.session.screen, pane.last)
        board.layout()
        home = first.tile.home
        self.assertIn("Home on A123", home.accessibilityLabel())
        MacTests().assert_button_clickable(board.root, home)
        second.tile.tools.performClick_(None)
        with patch.object(first.controls, "shortcut") as shortcut:
            home.performClick_(None)
            shortcut.assert_called_once_with("cmd+h")
        self.assertTrue(board.in_grid)
        self.assertTrue(board.tools.isHidden())
        self.assertIs(board.current, first)
        self.assertEqual(self.window.firstResponder(), first.tile.canvas)
        first.controls = Controls(first.device, first.session.screen, first.last)
        board.cardHome_(home)
        first.tile.update(first, True)
        self.assertIsNot(first.tile.home, home)
        board.cardHome_(home)
        first.device.ready.return_value = False
        board.cardHome_(first.tile.home)
        first.tile.update(first, True)
        self.assertIsNone(first.tile.home)
        first.device.send.assert_not_called()
        second.device.send.assert_not_called()

    def test_grid_card_controls_target_only_the_explicit_receiver(self):
        from .test_mac_preview import MacTests
        board, first, second = self.board, self.first, self.add_second()
        for pane in (first, second):
            pane.device = MagicMock(error=None, link=None)
            pane.controls = Controls(pane.device, pane.session.screen, pane.last)
        self.window.setContentSize_((382, 480))
        board.toggle.performClick_(None)
        for pane in (first, second):
            for button in (pane.tile.expand, pane.tile.tools):
                self.assertIsNotNone(button.image())
                self.assertIn(pane.tile.code, button.accessibilityLabel())
                MacTests().assert_button_clickable(board.root, button)
        tools = board.tools
        first.tile.tools.performClick_(None)
        self.assertIs(board.current, first)
        self.assertTrue(board.in_grid)
        self.assertEqual(tools.name.stringValue(), "A123")
        self.assertTrue(all(item.isHidden() for item in (board.strip, board.toggle, board.plus, board.directory)))
        self.assertEqual(set(tools.items), {"home", "disconnect", "details", "stop"})
        for button in [tools.dismiss, *tools.items.values()]:
            MacTests().assert_button_clickable(board.root, button)
        first.device.send.assert_not_called()
        home = tools.items["home"]
        home.performClick_(None)
        self.assertTrue(first.device.send.called)
        self.assertEqual(self.window.firstResponder(), first.tile.canvas)
        first.device.send.reset_mock()
        second.tile.tools.performClick_(None)
        self.assertIs(tools.pane, second)
        self.assertEqual(tools.name.stringValue(), "B456")
        tools.invoke_(home)
        first.device.send.assert_not_called()
        second.device.send.assert_not_called()
        board.engage(first)
        self.assertTrue(tools.isHidden())
        self.assertFalse(board.strip.isHidden())
        self.assertTrue(board.in_grid)
        first.tile.tools.performClick_(None)
        stale = tools.items["home"]
        first.controls = None
        tools.invoke_(stale)
        first.tile.update(first, True)
        self.assertNotIn("home", tools.items)
        self.assertIn("setup", tools.items)
        first.tile.tools.performClick_(None)
        self.assertTrue(tools.isHidden())
        first.tile.tools.performClick_(None)
        second.tile.expand.performClick_(None)
        self.assertTrue(tools.isHidden())
        self.assertFalse(board.in_grid)
        self.assertTrue(board.showing(second))
        self.assertFalse(board.toggle.state())
        first.device.send.assert_not_called()
        second.device.send.assert_not_called()

    def test_grid_input_and_focus_are_local_to_the_clicked_tile(self):
        from reports import KEYBOARD
        from digitizer import TOUCH
        second = self.add_second()
        for pane in (self.first, second):
            pane.device = MagicMock(error=None, link=None)
            pane.controls = Controls(pane.device, pane.session.screen, pane.last)
        self.board.toggle.performClick_(None)
        one, two = self.first.tile.canvas, second.tile.canvas
        key = MagicMock()
        key.modifierFlags.return_value = 0
        key.keyCode.return_value = 0
        key.characters.return_value = "a"
        with self.subTest("first responder"):
            self.window.makeFirstResponder_(one)
            one.keyDown_(key)
            two.keyDown_(key)
            self.assertIs(self.board.current, self.first)
            self.assertEqual(self.first.device.send.call_count, 2)
            self.assertEqual(self.first.device.send.call_args.args[0], KEYBOARD)
            second.device.send.assert_not_called()
            self.first.controls.contact("down", (80, 150), (160, 300))
            self.window.makeFirstResponder_(two)
            self.assertIsNone(self.first.controls.point)
            self.assertEqual(self.first.device.send.call_args.args[0], TOUCH)
            self.first.device.send.reset_mock()
            one.keyDown_(key)
            two.keyDown_(key)
            self.first.device.send.assert_not_called()
            self.assertEqual(second.device.send.call_count, 2)
            self.assertTrue(second.tile.card.focused)
            self.assertIs(self.board.current, second)
            self.assertFalse(self.first.tile.card.focused)
        self.board.toggle.performClick_(None)
        self.assertFalse(second.tile.card.focused)

    def test_devices_list_separates_confirmed_history_from_live_status(self):
        from devices import states, PhoneBook
        from .test_mac_preview import MacTests
        from pathlib import Path
        import tempfile
        board, first = self.board, self.first
        with tempfile.TemporaryDirectory() as folder:
            board.book = PhoneBook(Path(folder) / "test.json")
            second = self.add_second()
            self.assertEqual(states(first.phone, first), ("Set up", "Live", "Not set up", "Off"))
            self.assertTrue(board.book.save(first.phone, "Test phone"))
            self.assertFalse(board.book.save(second.phone, "test PHONE"))
            first.phone.subscriber = "permitted"
            saved_phone = first.phone
            board.book.write()
            self.assertFalse(first.allowed_peer("another"))
            self.assertFalse(second.allowed_peer("permitted"))
            self.window.setContentSize_(self.window.contentMinSize())
            board.directory.performClick_(None)
            self.assertFalse(board.listing.isHidden())
            self.assertTrue(second.view.isHidden())
            for button in (board.listing.done, board.listing.add, *board.listing.rows.keys()):
                MacTests().assert_button_clickable(board.root, button)
            first.session.worker.is_alive.return_value = False
            first.tick_(None)
            self.assertFalse(board.listing.isHidden())
            self.assertEqual(states(first.phone, first), ("Not set up", "Offline", "Not set up", "Off"))
            self.assertEqual(states(saved_phone, None), ("Set up", "Offline", "Set up", "Off"))
            self.assertEqual(second.saved_choices(), {"permitted": "Test phone"})
            self.assertIn((saved_phone, None), board.listing.rows.values())
            saved = PhoneBook(board.book.path)
            profile = saved.saved[saved_phone.slot]
            self.assertEqual(profile.label, "Test phone")
            self.assertEqual(states(profile, None), ("Set up", "Offline", "Set up", "Off"))
            self.assertNotIn("A123", board.book.path.read_text())
            self.assertTrue(second.session.screen.usable())
            board.listing.done.performClick_(None)
            self.assertIs(board.current, second)
            self.assertFalse(second.view.isHidden())

    def test_connect_first_then_save_and_reopen_offline_without_input(self):
        from devices import PhoneBook, states
        from .test_mac_preview import MacTests
        from pathlib import Path
        import tempfile
        board = self.board
        with tempfile.TemporaryDirectory() as folder:
            board.book = PhoneBook(Path(folder) / "test.json")
            board.directory.performClick_(None)
            session = Session()
            session.worker, session.pin = MagicMock(), "0000"
            with patch("preview.Session", return_value=session), patch("preview.Peripheral") as radio:
                board.listing.add.performClick_(None)
                radio.new.assert_not_called()
            second = board.current
            self.assertIsNot(self.first, second)
            self.assertFalse(board.book.saved)
            self.assertTrue(second.save_button.isHidden())
            self.assertEqual(states(second.phone, second), ("Not set up", "Waiting", "Not set up", "Off"))
            session.screen.video(picture("blue"))
            second.tick_(None)
            self.window.setContentSize_(self.window.contentMinSize())
            board.layout()
            MacTests().assert_button_clickable(board.root, second.save_button)
            with patch("devices.A.NSAlert") as alerts:
                second.save_button.performClick_(None)
                alert = alerts.new.return_value
                field, = alert.setAccessoryView_.call_args.args
                field.setStringValue_("Desk 2")
                _, accept = alert.beginSheetModalForWindow_completionHandler_.call_args.args
                accept(self.a.NSAlertFirstButtonReturn)
            self.assertEqual(second.phone.label, "Desk 2")
            self.assertEqual(len(board.book.saved), 1)
            self.assertTrue(second.save_button.isHidden())
            self.assertTrue(self.first.session.screen.usable())
            self.assertEqual(states(second.phone, second), ("Set up", "Live", "Not set up", "Off"))
            board.show(self.first)
            with patch("cloud_ui.background"):
                board.plus.performClick_(None)
            next(b for b in board.chooser.local_rows if b.title() == "Open").performClick_(None)
            self.assertIs(board.current, second)
            self.assertEqual(board.panes, [self.first, second])
            session.worker.is_alive.return_value = False
            second.tick_(None)
            with patch("cloud_ui.background"):
                board.plus.performClick_(None)
            self.assertFalse(board.chooser.isHidden())
            reconnect = next(btn for btn in board.chooser.local_rows if btn.title() == "Reconnect")
            new = Session()
            new.worker = MagicMock()
            with patch("preview.Session", return_value=new), patch("preview.Peripheral") as radio:
                reconnect.performClick_(None)
                self.assertIs(second.session, new)
                self.assertEqual(second.phone.label, "Desk 2")
                radio.new.assert_not_called()
                self.assertIsNone(second.controls)

    def test_new_pairing_in_second_tab_is_explicit_and_cannot_survive_session_end(self):
        from peripheral import CB
        from reports import KEYBOARD
        from digitizer import TOUCH
        second = self.add_second()
        with patch.object(CB, "CBPeripheralManager"), patch("preview.A.NSAlert") as alerts:
            second.action.performClick_(None)
            guide = second.guide
            self.assertEqual(guide.code.stringValue(), "B456")
            self.assertIsNone(self.first.guide)
            self.assertIsNone(second.device)
            CB.CBPeripheralManager.alloc.assert_not_called()
            guide.start.performClick_(None)
            self.assertIsNone(second.session_sheet)
            alerts.new.assert_not_called()
            self.assertIs(second.guide, guide)
            self.assertTrue(guide.start.isHidden())
            device = second.device
            manager = device.manager
            manager.state.return_value = CB.CBManagerStatePoweredOn
            device.peripheralManagerDidUpdateState_(manager)
            device.peripheralManager_didAddService_error_(manager, device.service, None)
            peer = MagicMock()
            peer.identifier.return_value = "new"
            for kind in (KEYBOARD, TOUCH):
                device.peripheralManager_central_didSubscribeToCharacteristic_(manager, peer, device.inputs[kind])
            second.tick_(None)
            self.assertIsNone(second.controls)
            enable = second.enable_button
            self.assertEqual(enable.title(), "Enable Control")
            self.assertEqual(second.action.title(), "Disconnect Input")
            self.assertIn("B456", enable.accessibilityHelp())
            self.assertIn("matching codes", enable.accessibilityHelp())
            self.assertIn("Enable Control", guide.next_step.stringValue())
            second.session.worker.is_alive.return_value = False
            second.tick_(None)
            self.assertIsNone(second.enable_button)
            self.assertFalse(second.canvas.contentFilters())
            second.enableControl_(enable)
            alerts.new.assert_not_called()
        self.assertIsNone(second.controls)
        self.assertFalse(second.phone.subscriber)
        self.assertTrue(self.first.session.screen.usable())
        manager.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_saved_target_in_a_fresh_tab_is_provisional_until_verified(self):
        from devices import Phone, PhoneBook
        from digitizer import TOUCH
        from reports import KEYBOARD
        from existing import CB
        from Foundation import NSUUID
        from pathlib import Path
        import tempfile

        folder = self.enterContext(tempfile.TemporaryDirectory())
        board = self.board
        board.book = PhoneBook(Path(folder) / "devices.json")
        first, second = self.first, self.add_second()
        key = NSUUID.UUID()
        phone = Phone(viewed=True, subscriber=str(key))
        self.assertTrue(board.book.save(phone, "Saved 1"))
        peer = MagicMock()
        peer.name.return_value, peer.identifier.return_value = "Test phone", key
        picker = second.welcome.picker
        with (patch.object(CB, "CBCentralManager"), patch.object(CB, "CBPeripheralManager"),
              patch("control_picker.paired_names", return_value=set())):
            second.existing.performClick_(None)
            picker.timer.invalidate()
            picker.timer = None
            link = picker.link
            cm = link.manager
            cm.state.return_value = CB.CBManagerStatePoweredOn
            cm.retrievePeripheralsWithIdentifiers_.return_value = [peer]
            cm.retrieveConnectedPeripheralsWithServices_.return_value = [peer]
            link.check(time.monotonic())
            menu = picker.menu()
            self.assertIsNone(menu.itemWithTitle_("Test phone"))
            title = f"Saved 1 · Test phone  (…{str(key)[-6:]})"
            self.assertTrue(menu.itemWithTitle_(title).isEnabled())
            cm.connectPeripheral_options_.assert_not_called()
            menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_(title))
            picker.finish()
            self.assertIs(second.pending_phone, phone)
            self.assertIsNot(second.phone, phone)
            self.assertFalse(first.saved_choices())
            self.assertFalse(first.allowed_peer(str(key)))
            self.assertTrue(second.save_button.isHidden())
            board.devices_(None)
            self.assertFalse(any(b.title() in ("Reconnect", "Remove") for b in board.listing.rows))
            board.listing.done.performClick_(None)
            device = second.device
            pm = device.manager
            pm.state.return_value = CB.CBManagerStatePoweredOn
            device.peripheralManagerDidUpdateState_(pm)
            device.peripheralManager_didAddService_error_(pm, device.service, None)
            cm.connectPeripheral_options_.assert_called_once_with(peer, None)
            pm.startAdvertising_.assert_not_called()
            link.centralManager_didConnectPeripheral_(cm, peer)
            for kind in (KEYBOARD, TOUCH):
                device.peripheralManager_central_didSubscribeToCharacteristic_(pm, peer, device.inputs[kind])
            second.tick_(None)
            self.assertIsNone(second.controls)
            enable = second.enable_button
            self.assertIn("Saved 1", enable.toolTip())
            self.assertIn("Test phone", enable.toolTip())
            self.assertIn("B456", enable.toolTip())
            self.assertIn(str(key)[-6:], second.status.stringValue())
            board.show(first)
            second.enableControl_(enable)
            self.assertIsNone(second.controls)
            self.assertIsNot(second.phone, phone)
            board.show(second)
            second.enable_button.performClick_(None)
            self.assertTrue(second.controls.valid())
            self.assertIs(second.phone, phone)
            self.assertIsNone(second.pending_phone)
            self.assertFalse(first.saved_choices())
            pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_cancelled_or_expired_guide_never_starts_bluetooth(self):
        from existing import CB
        tab = self.first
        with patch.object(CB, "CBPeripheralManager") as radio:
            for expired in (False, True):
                tab.action.performClick_(None)
                guide = tab.guide
                if expired:
                    tab.session.worker.is_alive.return_value = False
                    tab.tick_(None)
                else:
                    guide.close.performClick_(None)
                self.assertIsNone(tab.guide)
                tab.startPairing_(guide.start)
                self.assertIsNone(tab.device)
                self.assertIsNone(tab.controls)
                radio.alloc.assert_not_called()

    def test_guide_is_per_receiver_and_hidden_tab_cannot_start_pairing(self):
        from existing import CB
        second = self.add_second()
        with patch.object(CB, "CBPeripheralManager") as radio:
            second.action.performClick_(None)
            guide = second.guide
            self.board.show(self.first)
            self.assertTrue(guide.isHiddenOrHasHiddenAncestor())
            second.startPairing_(guide.start)
            radio.alloc.assert_not_called()
            self.board.show(second)
            self.board.toggle.performClick_(None)
            second.startPairing_(guide.start)
            radio.alloc.assert_not_called()
            self.board.show(second)
            self.assertTrue(guide.isHiddenOrHasHiddenAncestor())
            self.board.toggle.performClick_(None)
            self.assertFalse(guide.isHiddenOrHasHiddenAncestor())
            guide.start.performClick_(None)
            radio.alloc.assert_called_once()
            self.assertIsNone(self.first.device)
            self.assertIsNone(second.controls)
            second.startPairing_(guide.start)
            radio.alloc.assert_called_once()

    def test_pairing_guide_keeps_both_steps_visible_at_minimum_size(self):
        from .test_mac_preview import MacTests
        import preview_ui as ui
        from existing import CB
        tab = self.first
        self.addCleanup(self.a.NSApp.setAppearance_, self.a.NSApp.appearance())
        tab.mac_name = "Studio & Work <Mac>"
        with patch.object(CB, "CBPeripheralManager") as radio:
            for theme, height in ((1, 480), (2, 480), (1, 842), (2, 842)):
                ui.apply_appearance(theme)
                self.window.setContentSize_((382, height))
                self.board.layout()
                original = self.window.frame()
                tab.action.performClick_(None)
                guide = tab.guide
                self.assertIsNone(tab.device)
                self.assertIsNone(self.window.attachedSheet())
                self.assertFalse(self.a.NSIntersectsRect(guide.frame(), tab.canvas.frame()))
                self.assertGreaterEqual(tab.canvas.frame().size.width, 382)
                for button in (guide.start, guide.close, tab.existing, tab.action):
                    MacTests().assert_button_clickable(self.board.root, button)
                for item in (guide.bluetooth, guide.zoom):
                    self.assertTrue(item.image().isValid())
                    self.assertTrue(item.accessibilityLabel())
                    self.assertTrue(self.a.NSContainsRect(guide.page.visibleRect(), item.frame()))
                fields = [v for v in guide.page.subviews() if isinstance(v, self.a.NSTextField)]
                text = " ".join(v.stringValue() for v in fields)
                for step in ("Settings → Accessibility → Touch", ui.PAIRING_TIP, tab.mac_name,
                             "same code", ui.ZOOM_PATH, "Leave Zoom on at 1×"):
                    self.assertIn(step, text)
                for phrase in (ui.PAIRING_TIP, "Leave Zoom on at 1×", "Tap " + tab.mac_name):
                    field = next(f for f in fields if phrase in f.stringValue())
                    font, _ = field.attributedStringValue().attribute_atIndex_effectiveRange_(
                        self.a.NSFontAttributeName, field.stringValue().index(phrase), None)
                    expected = self.a.NSFont.systemFontOfSize_weight_(font.pointSize(), self.a.NSFontWeightSemibold)
                    self.assertEqual(font, expected)
                guide.start.performClick_(None)
                self.assertIs(tab.guide, guide)
                self.assertFalse(guide.next_step.isHidden())
                self.assertIsNone(tab.controls)
                tab.action.performClick_(None)
                self.assertIsNone(tab.guide)
                self.assertEqual(original, self.window.frame())

    def test_guide_stays_with_its_receiver_when_video_arrives(self):
        from existing import CB
        from .test_mac_preview import MacTests
        tab = self.first
        session = tab.session
        session.screen.frame = None
        tab.tick_(None)
        self.window.setContentSize_((382, 480))
        self.board.layout()
        with patch.object(CB, "CBPeripheralManager") as radio, patch.object(CB, "CBCentralManager"):
            tab.action.performClick_(None)
            tab.existing.performClick_(None)
            self.assertIsNone(tab.guide)
            radio.alloc.assert_not_called()
            self.assertIsNotNone(tab.welcome.picker.timer)
            tab.welcome.picker.reset()
            tab.action.performClick_(None)
            guide = tab.guide
            guide.start.performClick_(None)
            for width in (754, 382, 754):
                self.window.setContentSize_((width, 480))
                self.board.layout()
                self.assertFalse(self.a.NSIntersectsRect(tab.welcome.frame(), guide.frame()))
                self.assertTrue(self.a.NSContainsRect(tab.welcome.bounds(), tab.welcome.card.frame()))
                self.assertEqual(tab.welcome.destination.stringValue(), session.name)
                for item in (tab.missing, tab.action, guide.close):
                    MacTests().assert_button_clickable(self.board.root, item)
            session.screen.video(picture("blue"))
            tab.tick_(None)
            self.assertIs(tab.guide, guide)
            self.assertFalse(tab.canvas.isHidden())
            self.assertFalse(self.a.NSIntersectsRect(tab.canvas.frame(), guide.frame()))
            self.assertTrue(guide.start.isHidden())
            self.assertIsNone(tab.controls)
            radio.alloc.assert_called_once()

    def test_guide_manual_resize_and_close_leave_pairing_running(self):
        from existing import CB
        tab = self.first
        with patch.object(CB, "CBPeripheralManager"):
            tab.action.performClick_(None)
            guide = tab.guide
            guide.start.performClick_(None)
            device = tab.device
            self.window.setContentSize_((382, 480))
            self.board.layout()
            self.assertFalse(self.a.NSIntersectsRect(guide.frame(), tab.canvas.frame()))
            self.assertGreater(guide.scroll.contentSize().height, 0)
            self.assertGreater(tab.canvas.frame().size.height, 0)
            self.assertIsNotNone(device)
            guide.close.performClick_(None)
            self.assertIs(tab.device, device)
            self.assertIsNone(tab.controls)
            self.assertEqual(self.board.root.bounds().size.width, 382)
            self.assertFalse(tab.pair_tip.isHidden())

    def test_pairing_help_can_switch_to_target_picker_without_stopping_video(self):
        from existing import CB
        from preview_ui import apply_appearance
        from .test_mac_preview import MacTests
        tab = self.add_second()
        session = tab.session
        self.window.setContentSize_(self.window.contentMinSize())
        self.board.layout()
        with (patch.object(CB, "CBPeripheralManager"), patch.object(CB, "CBCentralManager"),
              patch("preview.A.NSAlert") as alerts):
            tab.action.performClick_(None)
            tab.guide.start.performClick_(None)
            pm = tab.device.manager
            pm.state.return_value = CB.CBManagerStatePoweredOn
            for theme in (1, 2):
                apply_appearance(theme)
                for delay in (11, 36):
                    tab.pairing_since = time.monotonic() - delay
                    tab.tick_(None)
                    self.assertEqual(tab.stalled, delay == 36)
                    self.assertTrue(tab.pair_tip.isHidden())
                    self.assertFalse(tab.guide.isHiddenOrHasHiddenAncestor())
                    self.assertFalse(self.a.NSIntersectsRect(tab.canvas.frame(), tab.guide.frame()))
                    for button in (tab.action, tab.missing):
                        MacTests().assert_button_clickable(self.board.root, button)
            tab.missing.performClick_(None)
            sheet = alerts.new.return_value
            _, choose = sheet.beginSheetModalForWindow_completionHandler_.call_args.args
            choose(self.a.NSAlertThirdButtonReturn)
            self.assertIs(tab.session, session)
            self.assertTrue(session.screen.usable())
            self.assertTrue(self.first.session.screen.usable())
            self.assertFalse(session.stopping)
            self.assertIsNone(tab.device)
            self.assertIsNotNone(tab.welcome.picker.timer)
            self.assertFalse(tab.existing.isHidden())
            pm.removeAllServices.assert_called_once()
            pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
            tab.welcome.picker.reset()

    def test_pairing_can_disconnect_after_subscriptions_without_arming_or_ending_video(self):
        from existing import CB
        from digitizer import TOUCH
        from reports import KEYBOARD
        from .test_mac_preview import MacTests
        tab = self.add_second()
        self.window.setContentSize_(self.window.contentMinSize())
        self.board.layout()
        with patch.object(CB, "CBPeripheralManager"), patch("preview.A.NSAlert") as alerts:
            tab.action.performClick_(None)
            tab.guide.start.performClick_(None)
            device = tab.device
            pm = device.manager
            pm.state.return_value = CB.CBManagerStatePoweredOn
            device.peripheralManagerDidUpdateState_(pm)
            device.peripheralManager_didAddService_error_(pm, device.service, None)
            peer = MagicMock()
            peer.identifier.return_value = "test"
            device.peripheralManager_central_didSubscribeToCharacteristic_(pm, peer, device.inputs[KEYBOARD])
            tab.tick_(None)
            self.assertEqual(tab.action.title(), "Cancel Pairing")
            self.assertTrue(tab.existing.isHidden())
            tab.canvas.touch(None, "down")
            device.peripheralManager_central_didSubscribeToCharacteristic_(pm, peer, device.inputs[TOUCH])
            tab.tick_(None)
            self.assertIn("Paired iPhone", tab.status.stringValue())
            self.assertTrue(tab.existing.isHidden())
            self.assertEqual(tab.enable_button.title(), "Enable Control")
            self.assertEqual(tab.action.title(), "Disconnect Input")
            tab.canvas.touch(None, "down")
            tab.tick_(None)
            self.assertIn("Tap not sent · Enable Control", tab.notice)
            self.assertIn("B456", tab.verify.stringValue())
            pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
            self.assertTrue(tab.pair_tip.isHidden())
            self.assertIsNone(tab.controls)
            for button in (tab.action, tab.enable_button):
                MacTests().assert_button_clickable(self.board.root, button)
            tab.action.performClick_(None)
            self.assertIsNone(tab.enable_button)
            self.assertFalse(tab.canvas.contentFilters())
            self.assertEqual(tab.status.stringValue(), "Live · View only")
            self.assertIsNone(tab.device)
            self.assertIsNone(tab.controls)
            self.assertTrue(tab.session.screen.usable())
            pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_new_pairing_ignores_offline_saved_phone_before_stopping_advertising(self):
        from devices import PhoneBook
        from digitizer import TOUCH
        from reports import KEYBOARD
        from existing import CB
        from pathlib import Path
        import tempfile

        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.board.book = PhoneBook(Path(folder) / "phones.json")
        first, other = self.first, self.add_second()
        first.phone.subscriber = "saved"
        self.assertTrue(self.board.book.save(first.phone, "First"))
        saved = first.phone
        first.session.worker.is_alive.return_value = False
        first.tick_(None)
        with patch.object(CB, "CBPeripheralManager"), patch("preview.A.NSAlert") as alerts:
            other.action.performClick_(None)
            other.guide.start.performClick_(None)
            device = other.device
            manager = device.manager
            manager.state.return_value = CB.CBManagerStatePoweredOn
            device.peripheralManagerDidUpdateState_(manager)
            device.peripheralManager_didAddService_error_(manager, device.service, None)
            manager.startAdvertising_.assert_called_once()

            def subscribe(key):
                peer = MagicMock()
                peer.identifier.return_value = key
                for kind in (KEYBOARD, TOUCH):
                    device.peripheralManager_central_didSubscribeToCharacteristic_(
                        manager, peer, device.inputs[kind])
                    other.tick_(None)
            subscribe("saved")
            manager.stopAdvertising.assert_not_called()
            self.assertIsNone(device.peer)
            self.assertFalse(device.ready())
            self.assertIn("Another phone", other.pair_tip.stringValue())
            self.assertNotIn("Input ready", other.status.stringValue())
            self.assertIn("Ignored", device.progress())
            subscribe("new")
            self.assertTrue(device.ready())
            self.assertEqual(device.peer.identifier(), "new")
            self.assertIsNone(other.controls)
            other.enable_button.performClick_(None)
            alerts.new.assert_not_called()
            self.assertTrue(other.controls.valid())
            self.assertIsNone(other.guide)
            self.assertIsNone(device.pairing_filter)
            self.assertEqual(other.phone.subscriber, "new")
            self.assertFalse(first.phone.subscriber)
            self.assertIs(self.board.book.saved[saved.slot], saved)
            self.assertEqual(saved.subscriber, "saved")
            manager.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def saved_target(self):
        from devices import Phone, PhoneBook
        from existing import CB
        from Foundation import NSUUID
        from pathlib import Path
        import tempfile

        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.board.book = PhoneBook(Path(folder) / "test.json")
        key = NSUUID.UUID()
        profile = Phone(viewed=True, subscriber=str(key))
        self.assertTrue(self.board.book.save(profile, "Desk"))
        peer = MagicMock()
        peer.identifier.return_value = key
        peer.name.return_value = "Work phone"
        self.enterContext(patch("control_picker.paired_names", return_value=set()))
        self.enterContext(patch.object(CB, "CBPeripheralManager"))
        central = self.enterContext(patch.object(CB, "CBCentralManager"))
        cm = central.alloc.return_value.initWithDelegate_queue_options_.return_value
        cm.state.return_value = CB.CBManagerStateUnknown
        return profile, peer

    def control_menu(self, tab, peer):
        from existing import CB
        self.board.show(tab)
        tab.existing.performClick_(None)
        picker = tab.welcome.picker
        picker.timer.invalidate()
        picker.timer = None
        cm = picker.link.manager
        cm.state.return_value = CB.CBManagerStatePoweredOn
        cm.retrieveConnectedPeripheralsWithServices_.return_value = [peer]
        cm.retrievePeripheralsWithIdentifiers_.return_value = [peer]
        picker.link.check(time.monotonic())
        menu = picker.menu()
        self.addCleanup(picker.reset)
        return picker, menu

    def test_ending_saved_session_frees_its_target_for_another_live_receiver(self):
        first, other = self.first, self.add_second()
        profile, peer = self.saved_target()
        first.phone = profile
        active = other.session
        picker, menu = self.control_menu(other, peer)
        blocked = menu.itemWithTitle_("Work phone · In use on A123")
        self.assertIsNotNone(blocked)
        self.assertFalse(blocked.isEnabled())
        self.assertIsNone(menu.itemWithTitle_("Work phone"))
        picker.reset()
        first.session.worker.is_alive.return_value = False
        first.tick_(None)
        self.assertIsNone(first.tile.tab.toolTip())
        self.assertEqual(first.tile.tab.title(), "Setup")
        self.assertIs(other.session, active)
        self.assertTrue(active.screen.usable())
        picker, menu = self.control_menu(other, peer)
        title = f"Desk · Work phone  (…{profile.subscriber[-6:]})"
        self.assertTrue(menu.itemWithTitle_(title).isEnabled())
        menu.performActionForItemAtIndex_(menu.indexOfItemWithTitle_(title))
        picker.finish()
        self.assertIs(other.pending_phone, profile)
        self.assertIsNone(other.controls)
        self.assertIs(other.session, active)
        self.assertEqual(first.assigned_to(profile.subscriber), "B456")
        self.board.show(first)
        self.start(first, "C789", "green")
        self.assertIsNone(first.device)
        self.assertFalse(first.phone.slot)
        self.assertTrue(first.allowed_peer("different"))
        self.assertFalse(first.allowed_peer(profile.subscriber))
        self.assertIsNone(first.controls)

    def begin_reconnect(self, profile):
        from existing import CB
        first = self.first
        first.session.worker.is_alive.return_value = False
        first.tick_(None)
        self.board.devices_(None)
        session = Session()
        session.worker, session.pin = MagicMock(), "0000"
        with patch("preview.Session", return_value=session), patch.object(CB, "CBManager") as api:
            api.authorization.return_value = CB.CBManagerAuthorizationNotDetermined
            next(btn for btn in self.board.listing.rows if btn.title() == "Reconnect").performClick_(None)
        self.assertIs(first.session, session)
        self.assertIs(first.pending_phone, profile)
        self.assertIsNone(first.controls)
        cm = first.lookup.manager
        cm.state.return_value = CB.CBManagerStatePoweredOn
        return cm

    def test_reconnect_looks_up_only_saved_id_and_requires_this_receivers_confirmation(self):
        from existing import CB
        from digitizer import TOUCH
        from reports import KEYBOARD
        first, other = self.first, self.add_second()
        profile, peer = self.saved_target()
        original = self.board.book.path.read_bytes()
        cm = self.begin_reconnect(profile)
        self.assertFalse(other.saved_choices())
        cm.retrievePeripheralsWithIdentifiers_.return_value = [peer]
        first.tick_(None)
        self.assertIsNone(first.lookup)
        self.assertIs(first.pending_phone, profile)
        device = first.device
        pm = device.manager
        pm.state.return_value = CB.CBManagerStatePoweredOn
        device.peripheralManagerDidUpdateState_(pm)
        device.peripheralManager_didAddService_error_(pm, device.service, None)
        cm.connectPeripheral_options_.assert_called_once_with(peer, None)
        pm.startAdvertising_.assert_not_called()
        device.link.centralManager_didConnectPeripheral_(cm, peer)
        for kind in (KEYBOARD, TOUCH):
            device.peripheralManager_central_didSubscribeToCharacteristic_(pm, peer, device.inputs[kind])
        first.tick_(None)
        self.assertTrue(device.ready())
        self.assertIsNone(first.controls)
        session = first.session
        session.screen.video(picture("red"))
        first.tick_(None)
        self.assertIsNone(first.controls)
        self.assertIsNot(first.phone, profile)
        self.board.devices_(None)
        self.assertEqual(sum(1 for phone, _ in self.board.listing.rows.values() if phone is profile), 1)
        self.board.listing.done.performClick_(None)
        self.assertIn(session.name, first.enable_button.toolTip())
        self.assertIn(profile.label, first.enable_button.toolTip())
        first.enable_button.performClick_(None)
        self.assertIs(first.phone, profile)
        self.assertTrue(first.controls.valid())
        self.assertIn(profile.label, first.tile.tab.title())
        pm.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()
        first.action.performClick_(None)
        self.assertIsNone(first.controls)
        self.assertFalse(first.phone.subscriber)
        self.assertIs(first.session, session)
        self.assertTrue(session.screen.usable())
        self.assertIn(profile.subscriber, other.saved_choices())
        self.assertEqual(self.board.book.path.read_bytes(), original)
        cm.cancelPeripheralConnection_.assert_called_once_with(peer)

    def test_missing_saved_id_stays_view_only_even_when_the_name_matches(self):
        from Foundation import NSUUID
        profile, peer = self.saved_target()
        cm = self.begin_reconnect(profile)
        peer.identifier.return_value = NSUUID.UUID()
        cm.retrievePeripheralsWithIdentifiers_.return_value = [peer]
        cm.retrieveConnectedPeripheralsWithServices_.return_value = [peer]
        self.first.tick_(None)
        self.assertIsNone(self.first.device)
        self.assertIsNone(self.first.pending_phone)
        self.assertIn("unavailable", self.first.notice)
        cm.connectPeripheral_options_.assert_not_called()
        cm.scanForPeripheralsWithServices_options_.assert_not_called()
        self.assertIn(profile.subscriber, self.first.saved_choices())

    def test_reconnect_waits_for_permission_but_times_out_if_bluetooth_hangs_afterward(self):
        from existing import CB
        first = self.first
        profile, _ = self.saved_target()
        with patch.object(CB, "CBManager") as api:
            api.authorization.return_value = CB.CBManagerAuthorizationNotDetermined
            cm = self.begin_reconnect(profile)
            cm.state.return_value = CB.CBManagerStateUnknown
            first.lookup_until = time.monotonic() - 90
            first.tick_(None)
            self.assertIsNotNone(first.lookup)
            self.assertEqual(first.status.stringValue(), "Allow Bluetooth on Mac")
            self.assertEqual(first.action.title(), "Stop Waiting")
            api.authorization.return_value = CB.CBManagerAuthorizationAllowedAlways
            first.lookup.permission_check = 0
            first.tick_(None)
            self.assertIsNotNone(first.lookup)
            first.lookup_until = time.monotonic() - 1
            first.tick_(None)
            self.assertIsNone(first.lookup)
            self.assertIsNone(first.pending_phone)
            cm.connectPeripheral_options_.assert_not_called()

    def test_late_lookup_after_cancel_or_tab_reuse_does_not_attach(self):
        from existing import CB
        first = self.first
        profile, peer = self.saved_target()
        cm = self.begin_reconnect(profile)
        cm.state.return_value = CB.CBManagerStateUnknown
        link = first.lookup
        self.assertEqual(first.action.title(), "Stop Waiting")
        first.action.performClick_(None)
        self.assertEqual(first.action.title(), "Pair for Control")
        self.assertIsNone(first.pending_phone)
        self.assertIsNone(first.lookup)
        first.session.worker.is_alive.return_value = False
        first.tick_(None)
        self.start(first, "C789", "blue")
        cm.state.return_value = CB.CBManagerStatePoweredOn
        link.centralManagerDidUpdateState_(cm)
        link.centralManager_didConnectPeripheral_(cm, peer)
        first.tick_(None)
        self.assertFalse(first.phone.subscriber)
        self.assertIsNone(first.controls)
        self.assertIsNone(first.device)
        cm.connectPeripheral_options_.assert_not_called()
