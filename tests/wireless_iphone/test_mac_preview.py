"""Synthetic frames and fake Bluetooth subscriptions. Never start a radio or advert."""
from importlib.util import find_spec
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

from airplay import Screen
from digitizer import EMPTY, TOUCH, TOUCH_MAP, finger
from . import ROOT

# The app entry point runs with its directory on the import path.
sys.path.insert(0, str(ROOT / "mac"))
from session import Controls, Session, map_point
from reports import IDLE, KEYBOARD, MAP, key_report
from .test_airplay import encode


class InputTests(unittest.TestCase):
    def test_muted_session_keeps_the_original_receiver_and_code(self):
        import asyncio

        session = Session()
        with patch("session.serve") as serve, patch("session.PreviewReceiver") as rx:
            asyncio.run(session.receive())
            serve.assert_awaited_once_with(session.screen, session.listening, name=session.name,
                                           port=0, receiver_factory=session.make_receiver, session_timeout=None)
            session.make_receiver(name=session.name, pin="1234")
            rx.assert_called_once_with(name=session.name, pin="1234")
            self.assertRegex(session.name, r"^BetterMirroring [0-9A-F]{4}$")
            rx.return_value.audio.packets = 3
            self.assertIn("Audio muted · 3 audio packets discarded", session.playback_status())

    def test_session_has_no_limit_and_can_stop_during_startup(self):
        import asyncio

        session = Session()
        with patch("session.serve") as serve:
            asyncio.run(session.receive())
            self.assertIsNone(serve.await_args.kwargs["session_timeout"])
            session.request_stop()
            asyncio.run(session.receive())
            serve.assert_awaited_once()

    def setUp(self):
        self.screen = Screen()
        self.screen.frame = SimpleNamespace(width=498, height=1080)
        self.screen.updated = time.monotonic()
        self.device = MagicMock()
        self.device.ready.return_value = True
        self.controls = Controls(self.device, self.screen, (498, 1080))
        self.view = (400, 700)

    def test_mapping_and_bars(self):
        self.assertEqual(map_point((200, 350), self.view, (498, 1080)), (5000, 5000))
        self.assertEqual(map_point((200, 525), self.view, (498, 1080)), (5000, 2500))
        self.assertIsNone(map_point((10, 350), self.view, (498, 1080)))
        self.assertIsNone(map_point((200, 699), self.view, (400, 500)))
        self.assertIsNone(map_point((200, 350), self.view, (1080, 498)))

    def test_click_swipe_and_keys(self):
        c = self.controls
        sent = []
        self.device.send.side_effect = lambda *args: sent.append(args)
        c.contact("down", (200, 350), self.view)
        c.contact("up", (200, 350), self.view)
        c.contact("down", (200, 350), self.view)
        c.contact("move", (200, 525), self.view)
        c.contact("up", (200, 525), self.view)
        c.key(0, "A")
        c.key(36, "\r")
        self.assertEqual(sent, [
            (TOUCH, finger((5000, 5000))), (TOUCH, finger((5000, 5000), down=False)),
            (TOUCH, EMPTY), (TOUCH, finger((5000, 5000))), (TOUCH, finger((5000, 2500))),
            (TOUCH, finger((5000, 2500), down=False)), (TOUCH, EMPTY),
            (KEYBOARD, key_report("A")), (KEYBOARD, IDLE),
            (KEYBOARD, key_report("Enter")), (KEYBOARD, IDLE)])

    def test_rotation_or_stale_video_lifts_and_blocks_keys(self):
        self.controls.contact("down", (200, 350), self.view)
        self.screen.frame = SimpleNamespace(width=1080, height=498)
        self.controls.contact("move", (201, 370), self.view)
        self.device.send.assert_called_with(TOUCH, EMPTY)
        self.device.send.reset_mock()
        self.controls.key(0, "a")
        self.controls.shortcut("option+backspace")
        self.screen.frame = SimpleNamespace(width=498, height=1080)
        self.screen.updated -= 120
        self.controls.key(0, "a")
        self.controls.shortcut("cmd+shift+left")
        self.controls.contact("down", (200, 350), self.view)
        self.device.send.assert_not_called()

    def test_word_delete_releases_option_after_backspace(self):
        self.controls.shortcut("option+backspace")
        held = bytes([4]) + bytes(7)
        self.assertEqual([call.args for call in self.device.send.call_args_list], [
            (KEYBOARD, held), (KEYBOARD, bytes([4, 0, 42, 0, 0, 0, 0, 0])),
            (KEYBOARD, held), (KEYBOARD, IDLE)])

    def test_pending_gesture_is_never_resumed(self):
        self.controls.contact("down", (200, 350), self.view)
        self.controls.release()
        self.device.send.reset_mock()
        self.controls.contact("move", (200, 360), self.view)
        self.controls.contact("up", (200, 360), self.view)
        self.device.ready.return_value = False
        self.controls.key(0, "a")
        self.device.send.assert_not_called()

    def test_background_receiver_closes_and_forgets_frame(self):
        class Receiver:
            def __init__(self, **kwargs):
                self.port = kwargs["port"]

            async def serve(self):
                self.on_session(None)
                self.on_video(next(encode([Image.new("RGB", (240, 360), "red")])))
                self.on_end()

            async def close(self):
                pass

        session = Session()
        with patch("session.PreviewReceiver", Receiver), patch("airplay.route", return_value="127.0.0.1"):
            session.worker.start()
            session.worker.join(timeout=3)
        self.assertIsNone(session.error)
        self.assertFalse(session.worker.is_alive())
        self.assertEqual(session.screen.count, 1)
        self.assertIsNone(session.screen.frame)


@unittest.skipUnless(
    sys.platform == "darwin" and all(find_spec(m) for m in ("AppKit", "CoreBluetooth", "Quartz")),
    "macOS preview needs the optional PyObjC frameworks",
)
class MacTests(unittest.TestCase):
    def assert_button_clickable(self, root, button):
        w, h = button.bounds().size
        self.assertTrue(button.isEnabled())
        for point in ((w / 2, h / 2), (2, 2), (2, h - 2), (w - 2, 2), (w - 2, h - 2)):
            with self.subTest(button=button.title(), point=point):
                location = button.convertPoint_toView_(point, root.superview())
                self.assertEqual(root.hitTest_(location), button)

    def assert_settings_header_visible(self, sheet):
        import AppKit as a

        # A pane can paint over the header even when hit testing still succeeds.
        view = sheet.contentView()
        view.layoutSubtreeIfNeeded()
        bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
        view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
        scale = bitmap.pixelsWide() / view.bounds().size.width
        for item in view.subviews():
            if not isinstance(item, (a.NSButton, a.NSTextField, a.NSImageView)):
                continue
            if isinstance(item, a.NSButton):
                self.assert_button_clickable(view, item)
            # Sample inside the frame, excluding button borders and tab underlines.
            frame = a.NSInsetRect(item.frame(), 4, 4)
            x, y, w, h = [round(v * scale) for v in (*frame.origin, *frame.size)]
            samples = [bitmap.colorAtX_y_(i, j) for i in range(x, x + w, 4) for j in range(y, y + h, 4)]
            brightness = [c.redComponent() + c.greenComponent() + c.blueComponent() for c in samples]
            self.assertGreater(max(brightness) - min(brightness), 0.5, str(item))

    def test_settings_at_minimum_size_in_both_themes(self):
        import preview
        import preview_ui as ui

        a = ui.A
        app = a.NSApplication.sharedApplication()
        self.addCleanup(app.setAppearance_, app.appearance())
        owner = preview.Preview.new()
        owner.make_window()
        window = owner.window
        window.setContentSize_(window.contentMinSize())
        owner.layout()
        from dashboard import Dashboard
        board = Dashboard.new()
        board.build(owner)
        gear = board.settings_button
        self.assertIs(gear.superview(), board.root)
        self.assertGreaterEqual(gear.frame().origin.y, board.root.bounds().size.height - 42)
        self.assertEqual(gear.title(), "")
        self.assertIsNotNone(gear.image())
        self.assertEqual(gear.accessibilityLabel(), "Settings")
        self.assertEqual(gear.toolTip(), "Settings")
        self.assert_button_clickable(window.contentView(), gear)
        # Follow the real gear action without presenting a sheet on the desktop.
        owner.window = SimpleNamespace(contentView=window.contentView, attachedSheet=lambda: None,
                                       beginSheet_completionHandler_=MagicMock())
        gear.performClick_(None)
        panel = owner.setup
        header = panel.contentView().subviews()
        logo = next(v for v in header if isinstance(v, a.NSImageView))
        title = next(v for v in header if isinstance(v, a.NSTextField))
        self.assertEqual(title.stringValue(), "Settings\nBetterMirroring by Phone Harness")
        self.assertAlmostEqual(a.NSMidY(title.frame()), a.NSMidY(logo.frame()), delta=2)
        self.assertEqual([t.title() for t in panel.tabs], ["Preferences", "Account", "Cloud", "Setup"])
        self.assertFalse(panel.preferences.isHidden())
        self.assertTrue(panel.guide.isHidden())
        for theme in (1, 2):
            with self.subTest(appearance=ui.APPEARANCES[theme]):
                ui.apply_appearance(theme)
                self.assert_settings_header_visible(panel)
                for item in panel.themes + panel.outputs[:1]:
                    self.assert_button_clickable(panel.contentView(), item)
                upcoming = panel.outputs[1]
                self.assertFalse(upcoming.isEnabled())
                self.assertTrue(a.NSContainsRect(panel.preferences.bounds(), upcoming.frame()))
                self.assertLessEqual(upcoming.fittingSize().width, upcoming.frame().size.width)
                self.assertTrue(a.NSContainsRect(panel.preferences.bounds(), panel.note.frame()))
                with patch("cloud_client.login_stamp", return_value=None):
                    panel.account_tab.performClick_(None)
                self.assertFalse(panel.account.isHidden())
                for item in [*panel.tabs, panel.account.primary, panel.account.secondary]:
                    self.assert_button_clickable(panel.contentView(), item)
                self.assert_settings_header_visible(panel)
                panel.cloud_tab.performClick_(None)
                self.assertTrue(panel.account.isHidden())
                self.assertFalse(panel.cloud.isHidden())
                self.assertTrue(panel.preferences.isHidden())
                self.assertTrue(panel.guide.isHidden())
                for item in panel.cloud.subviews():
                    self.assertTrue(a.NSContainsRect(panel.cloud.bounds(), item.frame()))
                self.assert_settings_header_visible(panel)
                panel.setup_tab.performClick_(None)
                self.assertTrue(panel.cloud.isHidden())
                self.assertTrue(panel.preferences.isHidden())
                self.assertFalse(panel.guide.isHidden())
                self.assertEqual(panel.setup_tab.accessibilityValue(), 1)
                panel.page.scrollPoint_((0, panel.page.bounds().size.height))
                bottom = panel.page.visibleRect()
                self.assertGreater(bottom.origin.y, 0)
                self.assertAlmostEqual(a.NSMaxY(bottom), panel.page.bounds().size.height)
                self.assert_settings_header_visible(panel)
                panel.tabs[0].performClick_(None)
                self.assertFalse(panel.preferences.isHidden())
                self.assertTrue(panel.guide.isHidden())
                self.assertEqual(panel.tabs[0].accessibilityValue(), 1)

    def test_cloud_duration_saves_only_in_the_app_and_can_follow_cli_again(self):
        import preview_ui as ui
        from cloud_client import MINUTES_KEY, duration

        a = ui.A
        a.NSApplication.sharedApplication()
        stored = {}
        config = self.enterContext(patch("cloud_client.cloud.config.get",
                                         side_effect={"cloud.minutes": 15}.__getitem__))
        network = self.enterContext(patch("cloud_client.cloud._api"))
        defaults = self.enterContext(patch.object(ui.F, "NSUserDefaults")).standardUserDefaults.return_value
        defaults.stringForKey_.side_effect = stored.get
        defaults.setObject_forKey_.side_effect = lambda value, key: stored.update({key: value})
        defaults.removeObjectForKey_.side_effect = stored.pop

        def settings():
            panel = ui.SettingsSheet.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (380, 456)), a.NSWindowStyleMaskTitled, a.NSBackingStoreBuffered, False)
            panel.build(None)
            panel.cloud_tab.performClick_(None)
            return panel

        def edit(panel, text):
            panel.minutes.setStringValue_(text)
            panel.controlTextDidChange_(SimpleNamespace(object=lambda: panel.minutes))

        panel = settings()
        self.assertEqual(duration(), 15)
        self.assertEqual(panel.minutes.stringValue(), "15")
        panel.steps[1].performClick_(None)
        self.assertEqual(panel.minutes.stringValue(), "16")
        edit(panel, "1")
        self.assertFalse(panel.steps[0].isEnabled())
        edit(panel, "30")
        self.assertTrue(panel.steps[1].isEnabled())
        panel.steps[1].performClick_(None)
        self.assertEqual(panel.minutes.stringValue(), "31")
        self.assertNotIn("Limit", panel.limit.stringValue())
        with patch.object(panel, "sheetParent") as parent:
            for bad in ("", "0", "-1", "1.5", "not minutes"):
                edit(panel, bad)
                panel.closeSettings_(None)
                self.assertIn("whole number", panel.limit.stringValue())
                parent.return_value.endSheet_.assert_not_called()
                self.assertEqual(stored, {})
            edit(panel, "90")
            panel.closeSettings_(None)
            parent.return_value.endSheet_.assert_called_once()
        self.assertEqual(stored, {MINUTES_KEY: "90"})
        self.assertEqual(duration(), 90)
        panel = settings()
        self.assertEqual(panel.minutes.stringValue(), "90")
        with patch.object(panel, "sheetParent"):
            panel.follow.performClick_(None)
            panel.closeSettings_(None)
        self.assertEqual(stored, {})
        self.assertEqual(duration(), 15)
        self.assertTrue(all(c.args == ("cloud.minutes",) for c in config.call_args_list))
        network.assert_not_called()

    def test_appearance_is_remembered(self):
        import preview_ui as ui

        a = ui.A
        app = a.NSApplication.sharedApplication()
        self.addCleanup(app.setAppearance_, app.appearance())
        stored = {}
        with patch.object(ui.F, "NSUserDefaults") as defaults:
            values = defaults.standardUserDefaults.return_value
            values.stringForKey_.side_effect = stored.get
            values.setObject_forKey_.side_effect = lambda value, key: stored.update({key: value})
            panel = ui.SettingsSheet.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (380, 600)), a.NSWindowStyleMaskTitled, a.NSBackingStoreBuffered, False)
            panel.build(None)
            self.assertEqual(ui.appearance_index(), 0)
            for index in (1, 2, 0):
                panel.themes[index].performClick_(None)
                self.assertEqual(ui.appearance_index(), index)
                if index:
                    self.assertEqual(ui.dark(panel.effectiveAppearance()), index == 2)
                else:
                    self.assertIsNone(app.appearance())

    def test_audio_stays_muted_even_with_a_saved_iphone_choice(self):
        import preview_ui as ui

        a = ui.A
        a.NSApplication.sharedApplication()
        for previous in (None, "Mute", "iPhone", "Mac"):
            with self.subTest(previous=previous), patch.object(ui.F, "NSUserDefaults") as defaults:
                values = defaults.standardUserDefaults.return_value
                values.stringForKey_.side_effect = {"BetterMirroringAudio": previous}.get
                panel = ui.SettingsSheet.alloc().initWithContentRect_styleMask_backing_defer_(
                    ((0, 0), (380, 456)), a.NSWindowStyleMaskTitled, a.NSBackingStoreBuffered, False)
                panel.build(None)
                mute, upcoming = panel.outputs
                self.assertEqual(mute.title(), "Mute")
                self.assertTrue(mute.isEnabled())
                self.assertEqual(upcoming.title(), "iPhone · Coming soon")
                self.assertIn("Coming soon", upcoming.accessibilityLabel())
                self.assertFalse(upcoming.isEnabled())
                upcoming.performClick_(None)
                mute.performClick_(None)
                self.assertTrue(mute.primary)
                self.assertFalse(upcoming.primary)
                self.assertIn("Audio muted", Session().playback_status())
                values.setObject_forKey_.assert_not_called()

    def test_rounded_buttons_keep_their_full_click_targets(self):
        import preview
        from preview_ui import button_shape

        preview.A.NSApplication.sharedApplication()
        app = preview.Preview.new()
        app.make_window()
        app.window.setContentSize_(app.window.contentMinSize())
        app.layout()
        root = app.window.contentView()
        button = app.welcome.start
        for item in (button, app.action, app.home, app.existing):
            shape = button_shape(item.bounds())
            w, h = item.bounds().size
            self.assertTrue(shape.containsPoint_((w / 2, h / 2)))
            for corner in ((1, 1), (1, h - 1), (w - 1, 1), (w - 1, h - 1)):
                self.assertFalse(shape.containsPoint_(corner))
        for ended, error in ((False, None), (True, None), (True, "Unable to connect.")):
            app.welcome.show(ended=ended, error=error)
            with self.subTest(ended=ended, error=error):
                self.assertEqual(app.welcome.heading.stringValue(), "BetterMirroring")
                self.assertEqual(app.welcome.byline.stringValue(), "by Phone Harness")
                self.assertEqual(app.welcome.detail.stringValue(), error or "")
                self.assertEqual(button.title(), "Connect" if ended else "Connect iPhone")
                self.assert_button_clickable(root, button)

    def test_connection_choices_follow_the_picture_without_covering_it(self):
        import preview

        a = preview.A
        a.NSApplication.sharedApplication()
        app = preview.Preview.new()
        app.make_window()
        root = app.window.contentView()
        power = app.stop_button
        self.assertEqual(power.title(), "")
        self.assertEqual(power.imagePosition(), a.NSImageOnly)
        self.assertIsNotNone(power.image())
        self.assertEqual(power.accessibilityLabel(), "Stop Session")
        self.assertEqual(power.toolTip(), "Stop Session")
        self.assertTrue(power.isHidden())
        app.session = s = Session()
        s.name, s.pin, s.worker = "BetterMirroring DEMO", "0000", MagicMock()
        self.addCleanup(app.idle)
        app.tick_(None)
        for live in (False, True, False):
            if live:
                s.screen.video(next(encode([Image.new("RGB", (240, 360), "red")])))
            else:
                s.screen.frame = None
            app.tick_(None)
            for size in (app.window.contentMinSize(), (414, 842)):
                app.window.setContentSize_(size)
                app.layout()
                with self.subTest(live=live, size=size):
                    self.assert_button_clickable(root, power)
                    self.assertFalse(hasattr(app, "settings_button"))
                    self.assertLessEqual(a.NSMaxX(power.frame()), size[0])
                    for choice in (app.existing, app.action):
                        self.assert_button_clickable(root, choice)
                        self.assertEqual(choice.isDescendantOf_(app.welcome.fields), not live)
                        if live:
                            frame = choice.convertRect_toView_(choice.bounds(), root)
                            self.assertFalse(a.NSIntersectsRect(frame, app.canvas.frame()))
                    if not live:
                        self.assertTrue(a.NSContainsRect(app.welcome.bounds(), app.welcome.card.frame()))
                        self.assertGreater(a.NSMinY(app.existing.frame()), a.NSMaxY(app.action.frame()))
        with patch("preview.Peripheral") as peripheral:
            device = peripheral.new.return_value
            device.error, device.link, device.status = None, None, "Waiting"
            device.ready.return_value = False
            from existing import CB
            with patch.object(CB, "CBCentralManager"):
                app.existing.performClick_(None)
                device.start.assert_not_called()
                app.welcome.picker.listenForPhone_(None)
            device.start.assert_called_once_with(existing=True)
            app.action.performClick_(None)  # Cancel the pending request.
            device.stop.assert_called_once()
            app.action.performClick_(None)
            self.assertIsNone(app.device)
            self.assertIsNone(app.window.attachedSheet())
            app.guide.start.performClick_(None)
            device.start.assert_called_with()
            app.disconnect()

    def test_manual_start_stop_and_restart_without_a_radio(self):
        import preview

        preview.A.NSApplication.sharedApplication()
        app = preview.Preview.new()
        with patch("preview.Session") as factory:
            app.make_window()
            self.assertEqual(app.window.title(), "BetterMirroring")
            self.assertIsNotNone(app.welcome.mark.image())
            self.assertEqual(app.welcome.start.title(), "Connect iPhone")
            self.assertEqual(app.status.stringValue(), "No active session")
            self.assertIsNone(app.timer)
            app.act_(None)
            app.existing_(None)
            factory.assert_not_called()
            self.assertIsNone(app.device)
            first, second = Session(), Session()
            first.name, first.pin = "BetterMirroring A111", "1234"
            second.name, second.pin = "BetterMirroring B222", "5678"
            first.worker, second.worker = MagicMock(), MagicMock()
            factory.side_effect = [first, second]
            app.welcome.start.performClick_(None)
            self.addCleanup(app.idle)
            app.startSession_(None)
            factory.assert_called_once()
            self.assertEqual(app.welcome.destination.stringValue(), first.name)
            self.assertEqual(app.welcome.code.stringValue(), first.pin)
            self.assertEqual(app.status.stringValue(), "Waiting for iPhone")
            self.assertFalse(app.stop_button.isHidden())
            self.assertFalse(hasattr(app, "settings_button"))
            self.assert_button_clickable(app.window.contentView(), app.stop_button)
            self.assert_button_clickable(app.window.contentView(), app.details_button)
            self.assert_button_clickable(app.window.contentView(), app.action)
            self.assert_button_clickable(app.window.contentView(), app.existing)
            first.screen.video(next(encode([Image.new("RGB", (240, 360), "red")])))
            app.tick_(None)
            self.assertFalse(app.welcome.isHidden())
            self.assertTrue(app.welcome.card.isHidden())
            self.assertFalse(app.canvas.isHidden())
            self.assertEqual(app.canvas.frame(), app.welcome.frame())
            device = app.device = MagicMock(error=None, link=None)
            app.tick_(None)
            app.enable_button.performClick_(None)
            self.assertTrue(app.controls.valid())
            self.assert_button_clickable(app.window.contentView(), app.home)
            self.assert_button_clickable(app.window.contentView(), app.action)
            app.stop_button.performClick_(None)
            device.stop.assert_called_once()
            self.assertIsNone(app.controls)
            self.assertIsNone(app.canvas.image())
            self.assertTrue(first.stopping)
            self.assertFalse(app.welcome.start.isEnabled())
            app.startSession_(None)
            factory.assert_called_once()
            first.worker.is_alive.return_value = False
            app.tick_(None)
            self.assertIsNone(app.timer)
            self.assertIsNone(app.session)
            self.assertEqual(app.welcome.code.stringValue(), "")
            self.assertEqual(app.welcome.destination.stringValue(), "")
            self.assertEqual(app.welcome.heading.stringValue(), "BetterMirroring")
            self.assertEqual(app.welcome.byline.stringValue(), "by Phone Harness")
            self.assertEqual(app.status.stringValue(), "Preview ended")
            self.assertEqual(app.welcome.start.title(), "Connect")
            self.assertTrue(app.welcome.start.isEnabled())
            self.assertTrue(app.stop_button.isHidden())
            app.welcome.start.performClick_(None)
            self.assertEqual(app.welcome.destination.stringValue(), second.name)
            self.assertEqual(app.welcome.code.stringValue(), second.pin)
            self.assertEqual(app.window.title(), "BetterMirroring")
            second.worker.is_alive.return_value = False
            app.tick_(None)
            self.assertIsNone(app.session)
            self.assertEqual(app.welcome.start.title(), "Connect")
            self.assertEqual(app.status.stringValue(), "Preview ended")

    def test_settings_contains_the_setup_graphics_without_starting_a_session(self):
        import preview
        from preview_ui import SetupPage

        a = preview.A
        a.NSApplication.sharedApplication()
        page = SetupPage.alloc().initWithFrame_(((0, 0), (340, 1)))
        page.build("BetterMirroring ABCD")
        text = " ".join(v.stringValue() for v in page.subviews() if isinstance(v, a.NSTextField))
        for item in ("Connect iPhone", "Screen Mirroring", "Paired Devices",
                     "Pair for Control → Start Pairing",
                     "Settings → Accessibility → Touch → AssistiveTouch → Devices → Bluetooth Devices",
                     "Accessibility → Zoom", "1×", "Enable Control", "Stop Session"):
            self.assertIn(item, text)
        self.assertNotIn("Check Control", text)
        self.assertNotIn("Settings → Bluetooth", text)
        self.assertNotIn("PH Keys", text)
        images = [v.image() for v in page.subviews() if isinstance(v, a.NSImageView)]
        self.assertEqual(len(images), 3)
        self.assertTrue(all(image.isValid() for image in images))

    def test_word_delete_requires_focused_canvas_and_enabled_control(self):
        import preview

        a = preview.A
        a.NSApplication.sharedApplication()
        event = a.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            a.NSEventTypeKeyDown, (0, 0), a.NSEventModifierFlagOption, 0, 0, None,
            "\x7f", "\x7f", False, 51)
        canvas = MagicMock()
        canvas.isHiddenOrHasHiddenAncestor.return_value = False
        canvas.visibleRect.return_value = ((0, 0), (240, 360))
        window = canvas.window.return_value
        window.firstResponder.return_value = canvas
        window.isKeyWindow.return_value = False
        self.assertFalse(preview.Canvas.handle_edit(canvas, event))
        window.isKeyWindow.return_value = True
        window.firstResponder.return_value = None
        self.assertFalse(preview.Canvas.handle_edit(canvas, event))
        canvas.owner.controls.shortcut.assert_not_called()
        window.firstResponder.return_value = canvas
        canvas.isHiddenOrHasHiddenAncestor.return_value = True
        self.assertFalse(preview.Canvas.handle_edit(canvas, event))
        canvas.isHiddenOrHasHiddenAncestor.return_value = False
        self.assertTrue(preview.Canvas.handle_edit(canvas, event))
        canvas.owner.controls.shortcut.assert_called_once_with("option+Backspace")
        canvas.owner.controls = None
        self.assertFalse(preview.Canvas.handle_edit(canvas, event))

    def test_editing_shortcuts_and_local_app_shortcuts(self):
        import preview
        from reports import keys

        option = preview.A.NSEventModifierFlagOption
        cmd = preview.A.NSEventModifierFlagCommand
        shift = preview.A.NSEventModifierFlagShift
        ctrl = preview.A.NSEventModifierFlagControl
        for code, text, flags, expected in [
                (51, "\x7f", option, (4, 42)), (117, "", option, (4, 76)),
                (51, "\x7f", cmd, (8, 42)), (123, "", option | shift, (6, 80)),
                (124, "", cmd, (8, 79)), (125, "", shift, (2, 81)),
                (126, "", cmd | shift, (10, 82)), (6, "Z", cmd | shift, (10, 29)),
                (0, "a", cmd, (8, 4)), (8, "c", cmd, (8, 6)), (7, "x", cmd, (8, 27)),
                (9, "v", cmd, (8, 25)), (6, "z", cmd, (8, 29)),
                (12, "q", cmd, None), (13, "w", cmd, None), (51, "", ctrl | option, None),
                (51, "", cmd | option, None), (51, "", cmd | shift, None),
                (51, "", 0, None), (0, "a", option, None), (8, "c", ctrl, None)]:
            with self.subTest(code=code, flags=flags):
                event = MagicMock()
                event.keyCode.return_value = code
                event.modifierFlags.return_value = flags
                event.charactersIgnoringModifiers.return_value = text
                combo = preview.editing_shortcut(event)
                if expected is None:
                    self.assertIsNone(combo)
                else:
                    packets = keys(combo)
                    self.assertEqual((packets[1][0], packets[1][2]), expected)
                    self.assertEqual(packets[-1], IDLE)

    def test_new_pairing_requires_explicit_control_and_clears_video(self):
        import preview

        preview.A.NSApplication.sharedApplication()
        delegate = preview.Preview.new()
        delegate.make_window()
        delegate.session = Session()
        delegate.session.worker = MagicMock()
        delegate.last = delegate.last_state = delegate.displayed = None
        delegate.notice = ""
        delegate.until = 0
        delegate.tick_(None)
        self.assertIsNone(delegate.device)
        self.assertIsNone(delegate.canvas.image())

        screen = delegate.session.screen
        screen.video(next(encode([Image.new("RGB", (498, 1080), "red")])))
        delegate.tick_(None)
        self.assertEqual(tuple(delegate.canvas.image().size()), (498, 1080))
        self.assertIsNone(delegate.controls)
        self.assertIn("View only", delegate.status.stringValue())
        delegate.canvas.touch(None, "down")
        self.assertIn("Pair for Control", delegate.notice)
        delegate.tick_(None)
        self.assertIn("Tap not sent", delegate.status.stringValue())
        self.assertFalse(delegate.action.isHidden())
        self.assertFalse(delegate.existing.isHidden())
        device = delegate.device = MagicMock(error=None, link=None)
        device.ready.return_value = True
        delegate.tick_(None)
        self.assertTrue(delegate.existing.isHidden())
        self.assertEqual(delegate.enable_button.title(), "Enable Control")
        self.assertEqual(delegate.action.title(), "Disconnect Input")
        delegate.canvas.touch(None, "down")
        self.assertIn("Enable Control", delegate.notice)
        self.assertIsNone(delegate.controls)
        device.send.assert_not_called()
        with patch("preview.A.NSAlert") as alerts:
            delegate.enable_button.performClick_(None)
            alerts.new.assert_not_called()
        self.assertEqual(delegate.notice, "")
        device.send.assert_not_called()
        self.assertTrue(delegate.controls.valid())
        delegate.controls.contact("down", (200, 350), (400, 700))
        delegate.windowDidResignKey_(None)
        device.send.assert_called_with(TOUCH, EMPTY)
        screen.close()
        delegate.tick_(None)
        self.assertIsNone(delegate.canvas.image())
        self.assertIsNone(delegate.controls)
        device.stop.assert_called_once()

    def test_service_and_encrypted_read(self):
        from peripheral import hid_service, SECURE
        service, values, inputs = hid_service()
        self.assertEqual(len(service.UUID().data()), 16)
        self.assertIn(MAP + TOUCH_MAP, values.values())
        self.assertTrue(all(char.permissions() & SECURE for char in values))
        self.assertEqual(bytes(inputs[TOUCH].descriptors()[0].value()), bytes([TOUCH, 1]))

    def test_bluetooth_progress_requires_real_subscriptions(self):
        from peripheral import CB, Peripheral, hid_service
        with patch.object(CB, "CBPeripheralManager"):
            device = Peripheral.new()
            device.start()
        device.service, device.values, device.inputs = hid_service()
        self.assertIn("No keyboard or touch requests", device.progress())
        request = MagicMock()
        request.characteristic.return_value = next(
            c for c, value in device.values.items() if value == MAP + TOUCH_MAP)
        request.offset.return_value = 4096
        device.peripheralManager_didReceiveReadRequest_(device.manager, request)
        self.assertFalse(device.accessed)
        request.offset.return_value = 0
        device.peripheralManager_didReceiveReadRequest_(device.manager, request)
        request.setValue_.assert_called_once_with(MAP + TOUCH_MAP)
        self.assertIn("layout requested", device.progress())
        central = MagicMock()
        device.peripheralManager_central_didSubscribeToCharacteristic_(
            device.manager, central, device.inputs[KEYBOARD])
        self.assertIn("Waiting for touch", device.progress())
        self.assertFalse(device.ready())
        device.peripheralManager_central_didSubscribeToCharacteristic_(
            device.manager, central, device.inputs[TOUCH])
        self.assertTrue(device.ready())
        self.assertIn("Keyboard and touch subscribed", device.progress())
        device.manager.updateValue_forCharacteristic_onSubscribedCentrals_.assert_not_called()

    def test_missing_mac_offers_a_choice_without_switching_automatically(self):
        import preview

        preview.A.NSApplication.sharedApplication()
        delegate = preview.Preview.new()
        delegate.make_window()
        delegate.session = Session()
        delegate.session.worker = MagicMock()
        delegate.last = delegate.last_state = delegate.displayed = None
        delegate.notice, delegate.until = "", 0
        delegate.device = MagicMock(error=None, status="Waiting for iPhone…", kinds=set())
        delegate.device.progress.return_value = "No input subscriptions yet."
        delegate.device.ready.return_value = False
        delegate.pairing_since = time.monotonic()
        delegate.tick_(None)
        self.assertFalse(delegate.missing.isHidden())
        self.assertEqual(delegate.missing.title(), "Pairing Help…")
        delegate.pairing_since -= 11
        delegate.tick_(None)
        self.assertEqual(delegate.status.stringValue(), "Pairing…")
        delegate.pairing_since -= 25
        delegate.tick_(None)
        self.assertFalse(delegate.missing.isHidden())
        self.assertEqual(delegate.missing.title(), "Retry or Reconnect…")
        self.assertEqual(delegate.status.stringValue(), "No input yet")
        with patch.object(preview.A, "NSAlert") as alert:
            delegate.missing_(None)
            message, = alert.new.return_value.setInformativeText_.call_args.args
            self.assertIn("No input subscriptions yet.", message)
            self.assertIn(preview.PAIRING_PATH, message)
            self.assertIn("Zoom on at 1×", message)
            self.assertIsNotNone(delegate.guide)
            (_, choose) = alert.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            choose(preview.A.NSAlertSecondButtonReturn)
        self.assertIsNone(delegate.device)
        delegate.session.worker.join.assert_not_called()

    def test_recovery_only_restarts_pending_bluetooth_and_keeps_video(self):
        import preview

        preview.A.NSApplication.sharedApplication()
        delegate = preview.Preview.new()
        delegate.make_window()
        session = delegate.session = Session()
        session.worker = MagicMock()
        delegate.last = delegate.last_state = delegate.displayed = None
        delegate.notice, delegate.until = "", 0
        device = delegate.device = MagicMock(error=None, status="Waiting for iPhone…", kinds=set())
        device.ready.return_value = False
        delegate.pairing_since = time.monotonic()
        session.screen.video(next(encode([Image.new("RGB", (240, 360), "black")])))
        delegate.tick_(None)
        self.assertIn(preview.PAIRING_TIP, delegate.pair_tip.stringValue())
        self.assertIn("matching codes", delegate.pair_tip.stringValue())
        delegate.pairing_since -= 36
        delegate.tick_(None)
        self.assertEqual(delegate.status.stringValue(), "Live · No input yet")
        self.assertIsNone(delegate.controls)
        delegate.canvas.touch(None, "down")
        delegate.tick_(None)
        self.assertIn("Tap not sent", delegate.pair_tip.stringValue())
        self.assertFalse(delegate.pair_tip.isHidden())
        self.assertFalse(delegate.missing.isHidden())
        event = MagicMock()
        event.modifierFlags.return_value = 0
        delegate.canvas.keyDown_(event)
        self.assertIn("Key not sent", delegate.notice)
        device.send.assert_not_called()
        delegate.until = 0
        delegate.tick_(None)
        self.assertFalse(delegate.missing.isHidden())
        image = delegate.canvas.image()
        with patch.object(preview.A, "NSAlert") as alert, patch.object(preview, "Peripheral") as ble:
            ble.new.return_value.error = ble.new.return_value.link = None
            ble.new.return_value.ready.return_value = False
            delegate.missing_(None)
            _, choose = alert.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            choose(preview.A.NSAlertFirstButtonReturn + 3)
            device.stop.assert_called_once()
            ble.new.return_value.start.assert_called_once()
            delegate.missing_(None)
            _, choose = alert.new.return_value.beginSheetModalForWindow_completionHandler_.call_args.args
            delegate.device.ready.return_value = True
            choose(preview.A.NSAlertFirstButtonReturn + 3)
            ble.new.return_value.stop.assert_not_called()
        self.assertIs(delegate.session, session)
        self.assertIs(delegate.canvas.image(), image)
        self.assertIsNone(delegate.controls)
        session.worker.join.assert_not_called()

    def test_publish_hid_before_advertising_short_name(self):
        from peripheral import CB, Peripheral
        device = Peripheral.new()
        manager = MagicMock()
        manager.state.return_value = CB.CBManagerStatePoweredOn
        device.peripheralManagerDidUpdateState_(manager)
        manager.addService_.assert_called_once_with(device.info)
        device.peripheralManager_didAddService_error_(manager, device.info, None)
        manager.addService_.assert_called_with(device.service)
        manager.startAdvertising_.assert_not_called()
        device.peripheralManager_didAddService_error_(manager, device.service, None)
        advert = manager.startAdvertising_.call_args.args[0]
        self.assertEqual(advert[CB.CBAdvertisementDataLocalNameKey], "PH Keys")
        self.assertEqual(len(advert[CB.CBAdvertisementDataServiceUUIDsKey][0].data()), 2)

    def test_backpressure_and_other_subscriber(self):
        from peripheral import CB, Peripheral, hid_service
        device = Peripheral.new()
        with patch.object(CB, "CBPeripheralManager"):
            device.start()
        device.service, device.values, device.inputs = hid_service()
        manager = device.manager
        update = manager.updateValue_forCharacteristic_onSubscribedCentrals_
        update.side_effect = [False, True, True]
        central = MagicMock()
        for kind in (TOUCH, KEYBOARD):
            device.peripheralManager_central_didSubscribeToCharacteristic_(
                manager, central, device.inputs[kind])
        device.send(KEYBOARD, key_report("a"))
        device.send(KEYBOARD, IDLE)
        self.assertEqual(len(device.pending), 2)
        self.assertEqual(device.sent, {TOUCH: 0, KEYBOARD: 0})
        device.peripheralManagerIsReadyToUpdateSubscribers_(manager)
        self.assertFalse(device.pending)
        update.assert_called_with(IDLE, device.inputs[KEYBOARD], [central])
        update.side_effect = [True]
        device.send(TOUCH, EMPTY)
        self.assertEqual(device.sent, {TOUCH: 1, KEYBOARD: 2})
        device.peripheralManager_central_didSubscribeToCharacteristic_(
            manager, MagicMock(), device.inputs[TOUCH])
        self.assertFalse(device.ready())
        self.assertIn("Multiple", device.error)
