"""No real account, radio, browser sign-in or cloud sessions."""
from dataclasses import replace
from importlib.util import find_spec
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from . import ROOT
sys.path.insert(0, str(ROOT / "mac"))
import cloud_client as api


def account(sid=None):
    return {"uid": "account", "email": "test@example.invalid", "available": [
        dict(platform="android", kind="emulator", temporary=True, label="Temporary phone"),
        dict(platform="android", kind="emulator", label="Saved phone", id="saved", state="stored"),
        dict(platform="ios", kind="device", label="Studio iPhone", id="studio", session=sid,
             state="running" if sid else "available")]}


def info(**changes):
    return dict(dict(id="abc", device_id="studio", state="ready", platform="ios", expires_at=time.time()+800),
                **changes)


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(api.VIEWERS, ios="https://ios.example.invalid",
                                     android="https://android.example.invalid"))
        self.me = account("abc")
        self.phone = api.phones(self.me)[0]
        self.link = api.Connection(self.phone)
        self.token = self.enterContext(patch.object(api, "account_token", return_value="private"))
        self.identity = self.enterContext(patch.object(api, "account", return_value=(self.me, "private")))
        self.http = self.enterContext(patch.object(api.cloud, "_api"))
        self.duration = self.enterContext(patch.object(api, "duration", return_value=15))

    def test_only_catalog_choices_including_empty_saved_profile(self):
        self.http.return_value = []
        ios, saved, temporary = api.catalog()[0]
        self.assertEqual([p.id for p in (ios, saved, temporary)], ["studio", "saved", ""])
        self.assertEqual((saved.label, temporary.label), ("Android", "Android"))
        self.assertEqual((saved.detail, temporary.detail), ("Saved", "Temporary"))
        self.assertNotEqual(saved.key, temporary.key)
        self.me["available"][1]["state"] = "empty"
        self.me["available"][2].update(state="resetting", session=None)
        rows = api.catalog()[0]
        self.assertFalse(rows[0].available)
        self.assertTrue(rows[1].available)
        self.me["available"] = []
        self.assertFalse(api.catalog()[0])

    def test_temporary_start_has_no_profile_and_cannot_control_or_end_saved_session(self):
        self.http.side_effect = [[], [], {"id": "abc"}]
        link = api.Connection(api.catalog()[0][-1])
        link.open(15)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions", {
            "platform": "android", "kind": "emulator", "timeout_seconds": 900}))
        self.assertEqual(link.sid, "abc")
        for session in [info(), info(platform="android", kind="emulator", device_id=None, profile="saved"),
                        info(platform="android", kind="emulator", device_id=None, profile=None, profile_id="other"),
                        info(platform="android", kind="emulator", device_id=None)]:
            self.http.side_effect = [session, session]
            with self.assertRaises(api.Problem):
                link.check(True)
            with self.assertRaises(api.Problem):
                link.end()
            self.assertEqual(self.http.call_args.args, ("GET", "/sessions/abc"))

    def test_temporary_sessions_reopen_by_id_and_do_not_duplicate_on_stale_start(self):
        running = info(platform="android", kind="emulator", device_id=None, profile=None)
        self.http.return_value = []
        fresh = api.catalog()[0][-1]
        self.http.return_value = [info(), dict(running, profile="saved"), running, dict(running, id="second")]
        ios, saved, first, second = api.catalog()[0]
        self.assertEqual((first.sid, second.sid), ("abc", "second"))
        with self.assertRaises(api.Problem):
            api.Connection(fresh).open(15)
        link = api.Connection(first)
        link.open(None)
        self.assertTrue(all(c.args == ("GET", "/sessions") for c in self.http.call_args_list))
        self.http.return_value = running
        self.assertEqual(link.check(False), running["expires_at"])

    def test_session_lookup_failure_disables_temporary_start_only(self):
        self.http.side_effect = TimeoutError()
        ios, saved, temporary = api.catalog()[0]
        self.assertTrue(ios.available and saved.available)
        self.assertFalse(temporary.available)

    def test_explicit_start_by_device_or_profile_id_never_attaches_cli(self):
        self.identity.return_value = (account(), "private")
        self.http.return_value = {"id": "abc"}
        with patch.object(api.cloud, "_save_state") as save:
            for phone, key in zip(api.phones(account()), ["device_id", "profile_id"]):
                link = api.Connection(phone)
                link.open(15)
                method, route, body = self.http.call_args.args
                self.assertEqual((method, route, body[key], body["timeout_seconds"]),
                                 ("POST", "/sessions", phone.id, 900))
                self.assertIn("Idempotency-Key", self.http.call_args.kwargs["headers"])
                self.assertEqual(link.sid, "abc")
            save.assert_not_called()

    def test_start_loss_recovers_by_request_without_repeated_start(self):
        self.identity.return_value = (account(), "private")
        self.http.side_effect = [TimeoutError(), {"id": "abc"}]
        link = api.Connection(api.phones(account())[0])
        link.open(15)
        start, recovery = self.http.call_args_list
        self.assertEqual(recovery.args, ("GET", "/sessions/requests/" + start.kwargs["headers"]["Idempotency-Key"]))
        self.assertEqual(link.sid, "abc")

    def test_existing_uses_owner_grant_no_watch_or_start(self):
        self.link.open(15)
        url = "https://ios.example.invalid/test-viewer"
        self.http.side_effect = [info(), dict(url=url, expires_at=time.time()+500)]
        grant = self.link.check(True)
        self.assertEqual(grant.url, url)
        self.assertNotIn(url, repr(grant))
        self.assertEqual([c.args for c in self.http.call_args_list],
                         [("GET", "/sessions/abc"), ("GET", "/sessions/abc/owner-viewer")])

    def test_android_matches_profile_and_uses_android_origin(self):
        me = account()
        me["available"][1].update(session="abc", state="running")
        self.identity.return_value = (me, "private")
        link = api.Connection(api.phones(me)[1])
        url = "https://android.example.invalid/test-viewer"
        self.http.side_effect = [info(platform="android", profile="saved", device_id=None),
                                 dict(url=url, expires_at=time.time()+100)]
        self.assertEqual(link.check(True).url, url)

    def test_phone_buttons_only_post_named_offers_to_this_session(self):
        self.link.open(None)
        self.http.return_value = {"ops": ["nav.home", "input.keys", "device.rotate", "raw", "nav.home"]}
        buttons = self.link.buttons(time.time() + 50)
        self.assertEqual(buttons.offered, {"nav.home", "device.rotate"})
        self.assertNotIn("private", repr(buttons))
        self.http.assert_called_once_with("GET", "/sessions/abc/ops", token="private", timeout=10)
        for op in ("nav.back", "input.keys", "device.lock", "raw", "device.rotate"):
            with self.assertRaises(api.Problem):
                buttons.press(op)
        self.http.assert_called_once()
        self.http.return_value = {"result": None}
        buttons.press("nav.home")
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/abc/op", {"op": "nav.home", "kw": {}}))
        buttons.press("device.rotate", "landscape_left")
        self.assertEqual(self.http.call_args.args[2]["kw"], {"to": "landscape_left"})
        self.assertGreater(self.http.call_args.kwargs["timeout"], 200)
        self.http.reset_mock()
        self.http.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            buttons.press("nav.home")
        self.http.assert_called_once()

    def test_controls_fail_closed_on_malformed_catalog_account_change_and_expiry(self):
        self.link.open(None)
        for bad in ({}, {"ops": "nav.home"}, {"ops": ["nav.home", None]}):
            self.http.return_value = bad
            with self.assertRaises(api.Problem):
                self.link.buttons(time.time() + 50)
        self.http.return_value = {"ops": ["nav.home"]}
        buttons = self.link.buttons(time.time() + 50)
        self.http.reset_mock()
        with self.assertRaises(api.Problem):
            replace(buttons, expires=time.time()-5).press("nav.home")
        self.token.return_value = "changed"
        self.identity.return_value = (dict(self.me, uid="another"), "changed")
        with self.assertRaises(api.Problem):
            buttons.press("nav.home")
        self.http.assert_not_called()

    def test_screenshot_only_accepts_api_png(self):
        import base64
        self.link.open(None)
        self.http.return_value = {"ops": ["screen.capture"]}
        buttons = self.link.buttons(time.time()+60)
        for result in [None, {"png_b64": "bad!"}, {"png_b64": "YWJj"}]:
            self.http.return_value = {"result": result}
            with self.assertRaises(api.Problem):
                buttons.press("screen.capture")
        png = b"\x89PNG\r\n\x1a\nexample"
        self.http.return_value = {"result": {"png_b64": base64.b64encode(png).decode()}}
        self.assertEqual(buttons.press("screen.capture"), png)

    def test_no_input_or_end_on_mismatch(self):
        self.http.return_value = info(device_id="different")
        for operation in (self.link.end, lambda: self.link.check(True)):
            with self.assertRaises(api.Problem):
                operation()
        self.assertTrue(all(c.args == ("GET", "/sessions/abc") for c in self.http.call_args_list))
        self.identity.return_value = (dict(self.me, uid="other"), "changed")
        self.token.return_value = "changed"
        with self.assertRaises(api.Problem):
            self.link.end()
        self.assertEqual(self.http.call_count, 2)

    def test_changing_catalog_does_not_start_another_phone(self):
        self.identity.return_value = (account(), "private")
        with self.assertRaises(api.Problem):
            self.link.open(15)
        self.http.assert_not_called()

    def test_cloud_diagnostics_keep_account_and_viewer_data_private(self):
        phone = replace(self.phone, id="device-example", label="personal-label", sid="session-example")
        for value in (phone.uid, phone.id, phone.label, phone.sid):
            self.assertNotIn(value, repr(phone))
        url = "https://ios.example.invalid/view?example=private"
        self.assertNotIn(url, repr(api.Viewer(url, time.time() + 60)))
        for error in (api.cloud.CloudError(403, {"error": url}), OSError(url), ValueError(url)):
            self.assertNotIn("private", api.explain(error))

    def test_untrusted_viewer_and_expiry(self):
        for url in ("http://ios.example.invalid", "https://ios.example.invalid.evil.test",
                    "https://ios.example.invalid@evil.test", "https://android.example.invalid",
                    "https://ios.example.invalid/#leak", "https://ios.example.invalid\\@example.test"):
            self.assertFalse(api.viewer_allowed(url, "ios"))
        for expiry in (None, 0, float("inf"), time.time()+1234):
            self.http.side_effect = [info(), dict(url="https://ios.example.invalid/", expires_at=expiry)]
            with self.assertRaises(api.Problem):
                self.link.check(True)

    def test_preparing_and_reconnecting_never_issue_a_viewer(self):
        self.http.side_effect = [info(state="provisioning"), info(reconnecting=True), info(close_requested=1)]
        self.assertEqual(self.link.check(True).text, "Starting…")
        self.assertEqual(self.link.check(True).text, "Reconnecting…")
        with self.assertRaises(api.Ended):
            self.link.check(True)
        self.assertTrue(all(c.args == ("GET", "/sessions/abc") for c in self.http.call_args_list))

    def test_startup_estimates_use_progress_only_and_never_hold_at_zero(self):
        for progress, expected in [
                ({"phase": "queued", "queue_position": 2, "eta_seconds": 74}, "#2 in queue · About 1m 14s left"),
                ({"phase": "queued", "queue_position": 1}, "#1 in queue · 13s elapsed"),
                ({"phase": "booting", "eta_seconds": 31}, "Starting… · About 31s left"),
                ({"eta_seconds": 0}, "Still starting… · 13s elapsed"),
                ({"still_starting": True, "eta_seconds": 12}, "Still starting… · 13s elapsed"),
                ({"eta_seconds": True}, "Starting… · 13s elapsed"),
                ({"eta_seconds": -7}, "Starting… · 13s elapsed"),
                (None, "Starting… · 13s elapsed")]:
            self.http.return_value = info(state="provisioning", progress=progress, age_s=13)
            self.assertEqual(self.link.check(True).text, expected)
        self.assertTrue(all(c.args == ("GET", "/sessions/abc") for c in self.http.call_args_list))

    def test_session_deadline_is_distinct_from_expiring_viewer(self):
        self.http.return_value = info(expires_at=time.time() - 1)
        with self.assertRaises(api.Ended):
            self.link.check(True)
        self.http.assert_called_once()
        self.http.return_value = info(expires_at=None)
        with self.assertRaisesRegex(api.Problem, "Missing session"):
            self.link.check(True)

    def test_cli_default_is_independent_of_the_cli_start_cap(self):
        with patch.object(api.cloud.config, "get", return_value=120) as config:
            self.assertEqual(api.cli_minutes(), 120)
            config.assert_called_once_with("cloud.minutes")
        for value in [None, True, -5, 0, 2.5, "1e3", "0", "9" * 5000]:
            self.assertIsNone(api.parse_minutes(value))
        self.assertEqual(api.parse_minutes(" 90 "), 90)

    def test_confirmed_long_request_and_api_deadline_for_all_phone_types(self):
        me = account()
        self.identity.return_value = (me, "private")
        self.duration.return_value = 90
        for phone in api.phones(me):
            with self.subTest(phone=phone.detail):
                self.http.reset_mock()
                link = api.Connection(phone)
                ready = info(platform=phone.platform, kind="device" if phone.platform == "ios" else "emulator",
                             device_id=phone.id if phone.platform == "ios" else None,
                             profile=phone.id if phone.platform == "android" and not phone.temporary else None)
                self.http.side_effect = ([[]] if phone.temporary else []) + [{"id": "abc"}, ready]
                link.open(90)
                self.assertEqual(self.http.call_args.args[:2], ("POST", "/sessions"))
                self.assertEqual(self.http.call_args.args[2]["timeout_seconds"], 5400)
                self.assertEqual(link.check(False), ready["expires_at"])

    def test_server_decline_does_not_retry_or_shorten(self):
        self.identity.return_value = (account(), "private")
        self.duration.return_value = 120
        for status, error, guidance in [
            (400, "bad request", "Check the phone"),
            (400, "This provider does not support the requested session timeout", "Choose fewer minutes"),
            (422, "invalid duration", "Choose fewer minutes"),
        ]:
            with self.subTest(error=error):
                self.http.reset_mock()
                self.http.side_effect = api.cloud.CloudError(status, {"error": error})
                link = api.Connection(api.phones(account())[0])
                with self.assertRaisesRegex(api.Problem, guidance + ".*Settings → Cloud"):
                    link.open(120)
                self.http.assert_called_once()
                self.assertEqual(self.http.call_args.args[2]["timeout_seconds"], 7200)
                self.assertIsNone(link.sid)

    def test_open_running_session_ignores_new_default(self):
        self.duration.side_effect = AssertionError("must not change an existing session")
        self.link.open(None)
        self.http.assert_not_called()
        self.assertEqual(self.link.sid, "abc")

    def test_confirmed_duration_cannot_change_before_start(self):
        self.identity.return_value = (account(), "private")
        link = api.Connection(api.phones(account())[0])
        with self.assertRaisesRegex(api.Problem, "length changed"):
            link.open(5)
        self.http.assert_not_called()

    def test_end_only_exact_confirmed_session(self):
        self.http.return_value = info()
        self.link.end()
        self.assertEqual([c.args for c in self.http.call_args_list],
                         [("GET", "/sessions/abc"), ("DELETE", "/sessions/abc")])

    def test_clerk_device_approval_stores_in_cli_only(self):
        start = dict(verification_uri="https://example.invalid/signin", device_code="private", user_code="shown")
        tok = dict(access_token="private")
        self.http.return_value = self.me
        show = Mock()
        cancel = Mock()
        cancel.wait.return_value = cancel.is_set.return_value = False
        with patch.object(api.cloud, "_form_post", side_effect=[(200, start), (200, tok)]), \
                patch.object(api.cloud, "_store_tokens") as store, patch.object(api.cloud, "_save_state") as session:
            api.sign_in(cancel, show)
            show.assert_called_once_with(start["verification_uri"], "shown")
            store.assert_called_once_with(tok, email=self.me["email"])
            session.assert_not_called()

    def test_cancel_sign_in_does_not_write(self):
        stop = threading.Event()
        start = dict(verification_uri="https://example.invalid", device_code="private", user_code="shown")
        with patch.object(api.cloud, "_form_post", return_value=(200, start)), \
                patch.object(api.cloud, "_store_tokens") as store:
            api.sign_in(stop, lambda *_: stop.set())
            store.assert_not_called()


class SharedLoginTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, PHONE_HARNESS_HOME=folder))
        os.environ.pop("PHONE_HARNESS_API_KEY", None)
        self.post = self.enterContext(patch.object(api.cloud, "_form_post", return_value=(200, {})))
        self.enterContext(patch.object(api.cloud, "_oauth", return_value=("https://example.invalid", "test")))
        self.enterContext(patch.object(api.cloud, "attached", return_value=None))
        self.unlink = self.enterContext(patch.object(api.cloud.telemetry, "unlink_user"))

    def test_browser_login_and_logout_share_cli_credentials_only(self):
        self.post.side_effect = [
            (200, dict(verification_uri="https://example.invalid/login", device_code="test", user_code="shown")),
            (200, dict(access_token="access", refresh_token="refresh")), (200, {}), (200, {})]
        cancel = Mock()
        cancel.wait.return_value = cancel.is_set.return_value = False
        api.cloud._save_state({"test": "keep selection"})
        with patch.object(api.cloud, "_api", return_value=account()):
            api.sign_in(cancel, Mock())
        self.assertEqual(api.cloud._bearer(), "access")
        stamp = api.login_stamp()
        self.assertIsNotNone(stamp)
        api.sign_out(stamp)
        self.assertEqual([call.args[1]["token_type_hint"] for call in self.post.call_args_list[-2:]],
                         ["refresh_token", "access_token"])
        self.assertIsNone(api.login_stamp())
        self.assertIsNone(api.cloud._bearer(required=False))
        self.unlink.assert_called_once()
        self.assertEqual(api.cloud._load_state()["test"], "keep selection")

    def test_cli_account_change_and_api_key_override_protect_new_login(self):
        api.cloud._store_tokens({"access_token": "first"})
        before = api.login_stamp()
        api.cloud._store_tokens({"access_token": "next"})
        with self.assertRaisesRegex(api.Problem, "login changed"):
            api.sign_out(before)
        with patch.dict(os.environ, PHONE_HARNESS_API_KEY="override"):
            with self.assertRaisesRegex(api.Problem, "API_KEY"):
                api.sign_out(api.login_stamp())
        self.assertEqual(api.cloud._bearer(), "next")
        self.post.assert_not_called()
        self.unlink.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin" and find_spec("WebKit") and find_spec("CoreBluetooth"),
                     "macOS cloud viewer needs WebKit and PyObjC")
class CloudWindowTests(unittest.TestCase):
    def setUp(self):
        import preview
        from dashboard import Dashboard
        from .test_mac_dashboard import OffscreenBoardWindow
        self.a = preview.A
        self.a.NSApplication.sharedApplication()
        self.first = preview.Preview.new()
        with patch.object(preview.A, "NSWindow", OffscreenBoardWindow):
            self.first.make_window()
        self.board = Dashboard.new()
        self.board.build(self.first)
        self.window = self.first.window
        self.window.setContentSize_((382,480))
        self.board.layout()
        self.addCleanup(self.first.applicationWillTerminate_, None)
        self.me = account("abc")
        self.phone = api.phones(self.me)[0]
        self.duration = self.enterContext(patch.object(api, "duration", return_value=15))
        self.catalog = self.enterContext(patch.object(api, "catalog", return_value=(
            api.phones(self.me), 15)))
        self.enterContext(patch.object(api, "account_token", return_value="private"))
        self.check = self.enterContext(patch.object(api.Connection, "check", return_value=api.Loading("Starting…")))
        self.http = self.enterContext(patch.object(api.cloud, "_api"))
        self.enterContext(patch.object(api, "account", return_value=(self.me, "private")))

    def pump(self, predicate, timeout=5):
        import Foundation as F
        end = time.monotonic() + timeout
        while not predicate() and time.monotonic() < end:
            F.NSRunLoop.currentRunLoop().runUntilDate_(F.NSDate.dateWithTimeIntervalSinceNow_(.02))
        self.assertTrue(predicate())

    def test_plus_mixed_tabs_and_disconnect_keeps_session(self):
        b = self.board
        self.assertFalse(b.plus.isHidden())
        b.plus.performClick_(None)
        self.assertFalse(b.chooser.isHidden())
        self.assertEqual(b.panes, [self.first])
        self.pump(lambda: bool(b.chooser.rows))
        self.assertTrue(self.first.view.isHidden())
        self.assertEqual(len(b.chooser.rows), 4)
        button = next(btn for btn in b.chooser.rows if btn.title() == "Open")
        button.performClick_(None)
        pane = b.current
        self.assertIsNone(pane.device)
        self.assertIsNone(pane.controls)
        self.assertTrue(pane.tile.header.cloud)
        self.assertIn("Cloud", pane.tile.tab.accessibilityLabel())
        self.assertEqual(b.blank_tab(), self.first)
        b.toggle.performClick_(None)
        self.assertTrue(b.in_grid)
        self.assertIsInstance(pane.tile.heading, self.a.NSTextField)
        self.assertEqual(pane.tile.heading.stringValue(), "studio")
        self.assertEqual(pane.tile.kind.stringValue(), "Studio iPhone")
        self.assertIn("studio", pane.tile.tab.title())
        self.assertFalse(pane.tile.heading.isEditable())
        pane.tile.tab.performClick_(None)
        self.assertIs(b.current, pane)
        self.assertTrue(b.in_grid)
        for _ in range(3):
            b.plus.performClick_(None)
            self.assertFalse(b.chooser.isHidden())
            self.assertTrue(b.listing.isHidden())
            b.chooser.done.performClick_(None)
            self.assertIs(b.current, pane)
            self.assertEqual(b.panes, [self.first, pane])
        pane.tile.close.performClick_(None)
        self.assertEqual(b.panes, [self.first])
        self.http.assert_not_called()

    def test_open_all_joins_running_sessions_once_and_keeps_existing_tabs(self):
        from .test_mac_preview import MacTests
        from preview_ui import apply_appearance
        b, chooser = self.board, self.board.chooser
        ended = self.ended_tab()
        self.check.reset_mock()
        self.me["available"][1].update(session="saved-session", state="running")
        self.me["available"].append(dict(platform="ios", kind="device", id="idle", state="available"))
        temporary = dict(platform="android", kind="emulator", profile=None, state="ready")
        self.http.return_value = [dict(temporary, id=sid) for sid in ("one", "two")]
        phones = api.phones(self.me, self.http.return_value)
        self.catalog.return_value = (phones + [phones[-1]], 15)
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertIn("4 running cloud sessions", chooser.open_all.accessibilityLabel())
        for theme in (1, 2):
            apply_appearance(theme)
            b.layout()
            MacTests().assert_button_clickable(b.root, chooser.open_all)
            MacTests().assert_button_clickable(b.root, chooser.refresh)
        with patch("cloud_ui.confirm_start") as start, patch.object(api.cloud, "_save_state") as save:
            chooser.open_all.performClick_(None)
            chooser.openAll_(chooser.open_all)  # A second, late click can't queue more viewers.
            self.assertTrue(chooser.isHidden())
            self.assertIs(b.current, ended)
            self.pump(lambda: all(not p.busy for p in b.panes[1:]))
            self.assertIs(b.panes[0], self.first)
            self.assertEqual([p.link.sid for p in b.panes[1:]], ["abc", "saved-session", "one", "two"])
            self.assertTrue(all(not p.finished for p in b.panes[1:]))
            self.assertEqual(self.check.call_count, 4)
            self.assertTrue(all(c.args == ("GET", "/sessions") for c in self.http.call_args_list))
            start.assert_not_called()
            save.assert_not_called()
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertTrue(chooser.open_all.isHidden())
        self.assertEqual(len(chooser.open_rows), 4)

    def test_open_all_respects_search_grid_and_existing_viewer(self):
        b, chooser = self.board, self.board.chooser
        pane = self.open_test_viewer(self.phone)
        viewer = pane.viewer
        self.me["available"][1].update(session="saved-session", state="running")
        self.me["available"].append(dict(platform="ios", kind="device", id="other",
                                         session="other-session", state="running"))
        self.catalog.return_value = api.phones(self.me), 15
        self.check.return_value = api.Loading("Starting…")
        b.toggle_(None)
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertIn("2 running cloud sessions", chooser.open_all.accessibilityLabel())
        chooser.search.setStringValue_("local")
        chooser.filterPhones_(None)
        self.assertTrue(chooser.open_all.isHidden())
        chooser.search.setStringValue_("android")
        chooser.filterPhones_(None)
        self.assertIn("1 matching running cloud session", chooser.open_all.accessibilityLabel())
        chooser.open_all.performClick_(None)
        self.pump(lambda: not b.current.busy)
        self.assertTrue(b.in_grid)
        self.assertIs(pane.viewer, viewer)
        self.assertEqual([p.link.sid for p in b.panes[1:]], ["abc", "saved-session"])
        self.http.assert_not_called()

    def test_open_all_does_not_restart_a_session_that_just_ended(self):
        b, chooser = self.board, self.board.chooser
        self.me["available"][1].update(session="saved-session", state="running")
        self.catalog.return_value = api.phones(self.me), 15
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.me["available"][2].update(session=None, state="available")
        chooser.open_all.performClick_(None)
        self.assertEqual(len(b.panes), 3)
        self.pump(lambda: all(not p.busy for p in b.panes[1:]))
        self.assertTrue(b.panes[1].finished)
        self.assertFalse(b.panes[2].finished)
        self.assertEqual(b.panes[2].link.sid, "saved-session")
        self.check.assert_called_once()
        self.http.assert_not_called()

    def test_open_all_ignores_idle_phones_and_stale_replacements(self):
        b, chooser = self.board, self.board.chooser
        pane = self.open_test_viewer(self.phone)
        link = pane.link
        self.catalog.return_value = (api.phones(account("replacement")), 15)
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertTrue(chooser.open_all.isHidden())
        chooser.openAll_(chooser.open_all)
        self.assertFalse(chooser.isHidden())
        self.assertEqual(b.panes, [self.first, pane])
        self.assertIs(pane.link, link)
        self.http.assert_not_called()

    def test_plus_offers_local_setup_while_cloud_loads_and_ignores_late_reply(self):
        b = self.board
        with patch("cloud_ui.background") as jobs:
            b.plus.performClick_(None)
            for _ in range(10):
                b.add_(None)
            jobs.assert_called_once()
            self.assertTrue(b.chooser.new_local.isEnabled())
            b.chooser.new_local.performClick_(None)
            jobs.call_args.args[1](self.catalog.return_value, None)
        self.assertTrue(b.chooser.isHidden())
        self.assertFalse(b.chooser.rows)
        self.assertEqual(b.panes, [self.first])
        self.assertIsNone(self.first.session)
        self.http.assert_not_called()

    def test_explicit_end_confirms_and_deletes(self):
        b = self.board
        b.open_cloud(self.phone, 15)
        pane = b.current
        self.pump(lambda: not pane.busy)
        self.http.return_value = info()
        with patch("cloud_ui.ending") as prompt:
            pane.endSession_(None)
            self.http.assert_not_called()
            prompt.call_args.args[-1]()
            self.pump(lambda: pane.finished and not pane.changing)
        self.assertIn(pane, b.panes)
        self.assertFalse(pane.retry.isHidden())
        self.assertEqual(self.http.call_args.args, ("DELETE", "/sessions/abc"))

    def test_signed_out_then_refresh_and_reuse_same_cloud_tab(self):
        b = self.board
        self.catalog.side_effect = api.SignInRequired()
        b.add_(None)
        self.pump(lambda: not b.chooser.account_link.isHidden())
        self.assertFalse(b.chooser.scroll.isHidden())
        self.assertTrue(b.chooser.new_local.isEnabled())
        with patch.object(api, "login_stamp", return_value=None):
            panel = self.open_settings(b.chooser.account_link)
        self.assertFalse(panel.account.isHidden())
        self.assertEqual(panel.account.caption.stringValue(), "SIGN IN")
        self.assertTrue(panel.cloud.isHidden())
        self.catalog.side_effect = None
        b.chooser.refresh_(None)
        self.pump(lambda: bool(b.chooser.rows))
        for i in range(2):
            if i:
                b.add_(None)
                self.pump(lambda: bool(b.chooser.rows))
            next(btn for btn in b.chooser.rows if btn.title() == "Open").performClick_(None)
            self.pump(lambda: not b.current.busy)
        self.assertEqual(len(b.panes), 2)
        self.http.assert_not_called()

    def ended_tab(self):
        self.board.open_cloud(self.phone, None)
        pane = self.board.current
        self.pump(lambda: not pane.busy)
        pane.ended()
        self.assertFalse(pane.retry.isHidden())
        self.assertIsNone(pane.timer)
        return pane

    def set_catalog(self, sid, minutes=15):
        self.me.update(account(sid))
        self.catalog.return_value = api.phones(self.me), minutes
        self.duration.return_value = minutes
        return api.phones(self.me)[0]

    def test_start_in_picker_reuses_ended_phone_and_preserves_tab_order(self):
        pane = self.ended_tab()
        before = list(self.board.panes)
        self.set_catalog(None, 7)
        self.http.return_value = {"id": "new"}
        self.board.add_(None)
        self.pump(lambda: bool(self.board.chooser.rows))
        with patch("cloud_ui.confirm") as prompt:
            next(b for b, ph in self.board.chooser.rows.items() if ph.id == "studio").performClick_(None)
            self.http.assert_not_called()
            self.assertIn("7 min", prompt.call_args.args[1])
            prompt.call_args.args[-1]()
            self.pump(lambda: not pane.busy)
        self.assertIs(self.board.current, pane)
        self.assertEqual(self.board.panes, before)
        self.assertEqual(pane.link.sid, "new")
        self.assertFalse(pane.finished)
        self.assertTrue(pane.retry.isHidden())
        self.assertIsNotNone(pane.timer)
        self.http.assert_called_once()
        self.assertEqual(self.http.call_args.args[2]["timeout_seconds"], 420)

    def test_grid_reconnect_joins_replacement_without_start_or_charge(self):
        pane = self.ended_tab()
        self.set_catalog("from-cli")
        self.board.show(self.first)
        self.board.toggle.performClick_(None)
        self.assertFalse(pane.tile.retry.isHidden())
        with patch("cloud_ui.confirm") as prompt:
            pane.tile.retry.performClick_(None)
            self.pump(lambda: pane.link.sid == "from-cli" and not pane.busy)
            prompt.assert_not_called()
        self.assertIs(self.board.current, pane)
        self.assertTrue(self.board.in_grid)
        self.assertTrue(pane.view.isHidden())
        self.assertEqual(self.board.panes, [self.first, pane])
        self.http.assert_not_called()

    def test_reconnect_cancel_then_confirm_starts_once_in_place(self):
        pane = self.ended_tab()
        self.set_catalog(None)
        self.http.return_value = {"id": "new"}
        with patch("cloud_ui.confirm") as prompt:
            pane.retry.performClick_(None)
            self.pump(lambda: prompt.call_count == 1)
            self.assertFalse(pane.retry.isHidden())
            self.http.assert_not_called()
            pane.retry.performClick_(None)
            self.pump(lambda: prompt.call_count == 2)
            prompt.call_args.args[-1]()
            pane.reconnect_(None)
            self.pump(lambda: not pane.busy)
        self.assertEqual(pane.link.sid, "new")
        self.http.assert_called_once()
        self.assertEqual(self.http.call_args.args[:2], ("POST", "/sessions"))
        self.assertEqual(self.board.panes, [self.first, pane])

    def test_identity_uses_account_platform_and_phone_id_even_when_names_match(self):
        pane = self.ended_tab()
        self.assertIs(self.board.cloud_tab(replace(self.phone, label="Renamed", sid="new")), pane)
        for other in (replace(self.phone, uid="other"), replace(self.phone, platform="android"),
                      replace(self.phone, id="different")):
            self.assertIsNone(self.board.cloud_tab(other))
        self.catalog.return_value = ([replace(self.phone, uid="other")], 15)
        with patch("cloud_ui.confirm") as prompt:
            pane.retry.performClick_(None)
            self.pump(lambda: not pane.changing)
            prompt.assert_not_called()
        self.assertTrue(pane.finished)
        self.assertIn("unavailable", pane.message.stringValue())
        self.http.assert_not_called()

    def test_late_old_session_reply_cannot_end_replacement_or_load_old_viewer(self):
        self.board.open_cloud(self.phone, None)
        pane = self.board.current
        self.pump(lambda: not pane.busy)
        with patch("cloud_ui.background") as jobs:
            pane.poll()
            late = jobs.call_args.args[1]
        new = self.set_catalog("new")
        self.board.open_cloud(new, None)
        self.pump(lambda: not pane.busy)
        self.assertIs(pane, self.board.current)
        self.assertEqual(pane.link.sid, "new")
        late(None, api.Ended())
        late(api.Viewer("https://ios.example.invalid/should-not-open", time.time()+60), None)
        self.assertFalse(pane.finished)
        self.assertIsNone(pane.viewer)
        self.assertEqual(self.board.panes, [self.first, pane])

    def test_open_reply_after_session_ended_keeps_reconnect_visible(self):
        with patch("cloud_ui.background") as jobs:
            self.board.open_cloud(self.phone, None)
            pane = self.board.current
            pane.ended()
            jobs.call_args.args[1](None, None)
        self.assertTrue(pane.finished)
        self.assertFalse(pane.retry.isHidden())
        self.assertEqual(pane.message.stringValue(), "Session ended")
        self.http.assert_not_called()

    def test_reconnect_lookup_cannot_reopen_closed_tab(self):
        pane = self.ended_tab()
        with patch("cloud_ui.background") as jobs:
            pane.reconnect_(None)
            self.board.closeTab_(pane.tile.close)
            jobs.call_args.args[1](self.catalog.return_value, None)
        self.assertEqual(self.board.panes, [self.first])
        self.http.assert_not_called()

    def test_end_failure_keeps_tab_and_does_not_retry_delete(self):
        self.board.open_cloud(self.phone, 15)
        tab = self.board.current
        self.pump(lambda: not tab.busy)
        self.http.side_effect = [info(), TimeoutError()]
        with patch("cloud_ui.ending") as prompt:
            tab.endSession_(None)
            prompt.call_args.args[-1]()
            self.pump(lambda: not tab.retry.isHidden())
        self.assertIn(tab, self.board.panes)
        self.assertIn("unconfirmed", tab.status.stringValue())
        self.assertEqual([c.args[0] for c in self.http.call_args_list], ["GET", "DELETE"])

    def test_power_in_list_ends_after_disconnect(self):
        self.board.add_(None)
        self.pump(lambda: bool(self.board.chooser.rows))
        self.http.return_value = info()
        stop = next(btn for btn in self.board.chooser.rows if btn.title() == "")
        with patch("cloud_ui.ending") as prompt:
            stop.performClick_(None)
            self.http.assert_not_called()
            prompt.call_args.args[-1]()
            self.pump(lambda: not self.board.chooser.stopping)
        self.assertEqual(self.http.call_args.args, ("DELETE", "/sessions/abc"))

    def test_no_start_until_confirmed(self):
        b = self.board
        b.add_(None)
        self.pump(lambda: bool(b.chooser.rows))
        with patch("cloud_ui.confirm") as prompt, patch.object(b, "open_cloud") as start:
            next(btn for btn in b.chooser.rows if btn.title() == "Start…").performClick_(None)
            start.assert_not_called()
            prompt.call_args.args[-1]()
            self.assertEqual(start.call_args.args[0].id, "saved")
            self.assertEqual(start.call_args.args[1], 15)

    def test_temporary_choice_warns_and_keeps_saved_tab_separate(self):
        b = self.board
        b.add_(None)
        self.pump(lambda: bool(b.chooser.rows))
        with patch("cloud_ui.confirm") as prompt:
            button = next(btn for btn, phone in b.chooser.rows.items() if phone.temporary)
            self.assertIn("Temporary", button.accessibilityLabel())
            button.performClick_(None)
            self.http.assert_not_called()
            self.assertIn("discarded", prompt.call_args.args[2])
            self.http.side_effect = [[], {"id": "temp"}]
            prompt.call_args.args[-1]()
            tab = b.current
            self.pump(lambda: not tab.busy)
        self.assertIn("temp", tab.tile.tab.title())
        self.assertIn("temp", tab.tile.heading.stringValue())
        self.assertEqual(tab.name.stringValue(), "Android · temp")
        self.assertIn("Temporary", tab.tile.tab.accessibilityLabel())
        self.assertIs(b.cloud_tab(replace(tab.link.phone, sid="temp")), tab)
        self.assertIsNone(b.cloud_tab(replace(tab.link.phone, sid="other")))
        self.assertIsNone(b.cloud_tab(api.phones(self.me)[1]))
        tab.ended()
        self.catalog.return_value = ([replace(tab.link.phone, sid="other")], 15)
        tab.reconnect_(None)
        self.pump(lambda: not tab.changing)
        self.assertTrue(tab.finished)

    def test_android_progress_in_tab_and_grid_then_ended(self):
        self.me["available"][1].update(session="android", state="running")
        self.check.side_effect = [api.Loading("#2 in queue · About 1m left"), api.Loading("Still starting…")]
        self.board.open_cloud(api.phones(self.me)[1], None)
        pane = self.board.current
        self.pump(lambda: not pane.busy)
        self.assertEqual(pane.message.stringValue(), "#2 in queue · About 1m left")
        self.assertEqual(pane.status.stringValue(), "Cloud · Saved")
        self.assertIn(pane.message.stringValue(), pane.status.toolTip())
        self.assertTrue(pane.retry.isHidden())
        self.assertIsNone(pane.viewer)
        self.board.toggle.performClick_(None)
        self.board.show(pane)
        self.assertEqual(pane.tile.empty.stringValue(), pane.message.stringValue())
        pane.poll()
        self.pump(lambda: not pane.busy)
        self.assertEqual(pane.tile.empty.stringValue(), "Still starting…")
        pane.ended()
        self.assertFalse(pane.tile.retry.isHidden())
        self.assertNotIn("starting", pane.tile.status.stringValue())

    def test_chooser_minimum_size_and_scrolling(self):
        from devices import Phone
        b = self.board
        b.book.saved = {"desk": Phone("Desk", viewed=True, slot="desk")}
        b.add_(None)
        chooser = b.chooser
        self.pump(lambda: bool(chooser.rows))
        rows = [*chooser.rows, *chooser.local_rows]
        self.assertEqual(len(rows), 5)
        for button in rows:
            card = button.superview()
            self.assertLessEqual(self.a.NSMaxY(card.frame()), chooser.scroll.contentSize().height)
            self.assertLessEqual(self.a.NSMaxX(button.frame()), card.bounds().size.width)
        b.book.saved.update({str(i): Phone(f"Phone {i}", slot=str(i)) for i in range(8)})
        chooser.resize()
        self.assertGreater(chooser.document.frame().size.height, chooser.scroll.contentSize().height)
        self.assertEqual(len(chooser.local_rows), 9)

    def test_add_filters_local_cloud_and_open_tabs_without_starting_or_sending(self):
        from devices import Phone
        from .test_mac_dashboard import DashboardTests
        from .test_mac_preview import MacTests
        from preview_ui import apply_appearance
        b, chooser = self.board, self.board.chooser
        DashboardTests.start(self, self.first, "A123", "green")
        local = self.first.phone
        local.slot, local.label = "desk", "Studio Desk"
        b.book.saved = {"desk": local, "test": Phone("Studio Lab", viewed=True, slot="test")}
        pane = self.open_test_viewer(self.phone)
        b.toggle.performClick_(None)
        b.plus.performClick_(None)
        self.pump(lambda: chooser.job is None)
        self.assertEqual(len(chooser.open_rows), 2)
        self.assertIn("Connecting", next(b for b, r in chooser.open_rows.items() if r[1] is pane).accessibilityLabel())
        self.http.return_value = {"ops": ["nav.home"]}
        pane.webView_didFinishNavigation_(pane.viewer, None)
        self.pump(lambda: bool(pane.actions))
        self.http.reset_mock()
        self.assertIsNotNone(chooser.logo.image())
        self.assertEqual(chooser.brand.stringValue(), "Phone Harness")
        self.assertEqual(chooser.suffix.stringValue(), "/ cloud")
        self.assertIsNotNone(chooser.search.currentEditor())
        for theme in (1, 2):
            apply_appearance(theme)
            self.window.setContentSize_((555, 720))
            b.layout()
            buttons = [*chooser.rows, *chooser.local_rows]
            last_available = max(self.a.NSMaxY(btn.superview().frame()) for btn in buttons
                                 if btn not in chooser.open_rows and btn.title())
            for btn in chooser.open_rows:
                self.assertGreater(btn.superview().frame().origin.y, last_available)
                self.assertTrue(btn.superview().muted)
                self.assertIn("Live in session", btn.accessibilityLabel())
                MacTests().assert_button_clickable(b.root, btn)
            MacTests().assert_button_clickable(b.root, chooser.refresh)
            self.assertFalse(hasattr(chooser, "logout"))
        chooser.search.currentEditor().insertText_replacementRange_("STudio", (0, 0))
        self.pump(lambda: len(chooser.rows) == 2)
        self.assertEqual(len(chooser.local_rows), 2)
        self.assertEqual(len(chooser.open_rows), 2)
        for term, counts in [("a123", (1, 0)), ("android saved", (0, 1)), ("unknown", (0, 0)),
                             ("local", (2, 0)), ("cloud live", (0, 2))]:
            chooser.search.setStringValue_(term)
            chooser.filterPhones_(None)
            self.assertEqual((len(chooser.local_rows), len(chooser.rows)), counts)
        self.catalog.assert_called_once()
        original = list(b.panes)
        with patch.object(b, "open_cloud") as start:
            next(iter(chooser.open_rows)).performClick_(None)
            start.assert_not_called()
        self.assertTrue(b.showing(pane))
        self.assertEqual(b.panes, original)
        self.assertEqual(chooser.search.stringValue(), "")
        b.toggle.performClick_(None)
        b.plus.performClick_(None)
        with patch("preview.Session") as start:
            next(btn for btn, row in chooser.open_rows.items() if row[1] is self.first).performClick_(None)
            start.assert_not_called()
        self.assertTrue(b.showing(self.first))
        self.assertEqual(b.panes, original)
        self.http.assert_not_called()

    def test_add_keeps_cli_only_sessions_distinct_and_rejects_stale_open(self):
        b, chooser = self.board, self.board.chooser
        pane = self.open_test_viewer(self.phone)
        other = replace(self.phone, sid="replacement")
        self.catalog.return_value = ([other], 15)
        b.show(self.first)
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertEqual(len(chooser.open_rows), 1)
        stale = next(iter(chooser.open_rows))
        cli = next(btn for btn, phone in chooser.rows.items() if phone is other and btn.title())
        self.assertEqual(cli.title(), "Open")
        self.assertFalse(cli.superview().muted)
        pane.viewer_failed(pane.viewer)
        self.assertIn("Reconnect needed", next(iter(chooser.open_rows)).accessibilityLabel())
        pane.ended()
        chooser.openTab_(stale)
        self.assertFalse(chooser.open_rows)
        self.assertFalse(chooser.isHidden())
        self.assertIs(b.current, self.first)
        self.http.assert_not_called()

    def open_settings(self, sender=None):
        owner = self.first
        with patch.object(owner, "window") as window:
            window.attachedSheet.return_value = None
            window.contentView.return_value = self.board.root
            (sender or self.board.settings_button).performClick_(None)
            window.beginSheet_completionHandler_.assert_called_once()
        return owner.setup

    def test_account_browser_approval_keeps_private_data_out_of_view(self):
        panel = self.open_settings()
        page = panel.account
        self.enterContext(patch.object(api, "uses_api_key", return_value=False))
        stamp = self.enterContext(patch.object(api, "login_stamp", return_value=None))
        workspace = self.enterContext(patch("cloud_ui.A.NSWorkspace")).sharedWorkspace.return_value
        workspace.openURL_.return_value = True
        panel.account_tab.performClick_(None)
        page.secondary.performClick_(None)
        self.assertEqual(workspace.openURL_.call_args.args[0].absoluteString(), api.cloud.SIGNUP)
        self.assertEqual(page.caption.stringValue(), "SIGN IN")
        waiting = threading.Event()
        self.addCleanup(waiting.set)

        def pending(cancel, present):
            present("https://example.invalid/approve?private=hidden", "sample-code")
            waiting.wait(3)
            if not cancel.is_set():
                stamp.return_value = (1, 2)

        with patch.object(api, "sign_in", side_effect=pending):
            page.primary.performClick_(None)
            self.pump(lambda: page.code is not None)
            self.assertNotIn("sample-code", page.message.stringValue())
            self.assertNotIn("private", page.message.stringValue())
            page.secondary.performClick_(None)
            self.assertIn("sample-code", page.message.stringValue())
            panel.cloud_tab.performClick_(None)
            self.assertIsNone(page.code)
            self.assertNotIn("sample-code", page.message.stringValue())
            panel.account_tab.performClick_(None)
            self.assertEqual(page.caption.stringValue(), "SIGN IN")
            page.primary.performClick_(None)
            self.pump(lambda: page.code is not None)
            waiting.set()
            self.pump(lambda: page.caption.stringValue() == "SIGNED IN")
        self.assertIsNone(page.code)
        for field in (page.caption, page.message, page.headline):
            self.assertNotIn(self.me["email"], field.stringValue())
            self.assertNotIn("private", field.stringValue())
        self.http.assert_not_called()

    def test_account_errors_never_render_raw_responses_or_keys(self):
        panel = self.open_settings()
        page = panel.account
        with patch.object(api, "login_stamp", return_value=None), patch.object(api, "sign_in",
                side_effect=api.Problem("private response")):
            panel.account_tab.performClick_(None)
            page.primary.performClick_(None)
            self.pump(lambda: page.job is None)
            self.assertNotIn("private", page.message.stringValue())
        with patch.dict(os.environ, PHONE_HARNESS_API_KEY="private-key"):
            page.refresh()
            self.assertEqual(page.caption.stringValue(), "API KEY")
            self.assertNotIn("private-key", page.message.stringValue())
            self.assertTrue(page.primary.isHidden())

    def test_sign_out_requires_confirmation_disconnects_only_cloud_and_keeps_session(self):
        from .test_mac_dashboard import DashboardTests
        b, chooser = self.board, self.board.chooser
        local = DashboardTests.start(self, self.first, "A123", "green")
        pane = self.open_test_viewer(self.phone)
        panel = self.open_settings()
        with patch.object(api, "login_stamp", return_value=(1, 2)) as stamp, patch.object(api, "sign_out") as logout:
            panel.account_tab.performClick_(None)
            account = panel.account
            self.pump(lambda: not account.job)
            self.assertEqual(account.caption.stringValue(), "SIGNED IN")
            self.assertNotIn(self.me["email"], account.message.stringValue())
            account.primary.performClick_(None)
            logout.assert_not_called()
            self.assertIn("CLI", account.message.stringValue())
            self.assertIn("credits", account.message.stringValue())
            account.primary.performClick_(None)
            self.pump(lambda: not account.job)
            logout.assert_not_called()
            account.primary.performClick_(None)
            stamp.return_value = None
            account.secondary.performClick_(None)
            self.pump(lambda: not account.signing_out)
            logout.assert_called_once_with((1, 2))
            self.assertEqual(account.caption.stringValue(), "SIGN IN")
        self.assertTrue(pane.finished)
        self.assertIsNone(pane.viewer)
        self.assertIs(self.first.session, local)
        self.assertTrue(local.screen.usable())
        self.http.assert_not_called()

    def test_open_menu_refreshes_changed_cli_account_without_reusing_viewer(self):
        b, chooser = self.board, self.board.chooser
        pane = self.open_test_viewer(self.phone)
        with patch.object(api, "login_stamp", return_value=(1, 2)) as stamp:
            b.add_(None)
            self.pump(lambda: chooser.job is None)
            self.first.windowDidBecomeKey_(None)
            self.catalog.assert_called_once()
            self.catalog.return_value = ([replace(self.phone, uid="different")], 15)
            stamp.return_value = (3, 4)
            self.first.windowDidBecomeKey_(None)
            self.pump(lambda: chooser.job is None)
        self.assertFalse(hasattr(chooser, "identity"))
        self.assertEqual(chooser.login, (3, 4))
        self.assertIsNone(pane.viewer)
        self.assertFalse(chooser.open_rows)
        self.assertEqual(len(chooser.rows), 2)
        self.http.assert_not_called()

    def test_add_does_not_identify_pending_saved_control_as_live(self):
        from devices import Phone
        from .test_mac_dashboard import DashboardTests
        b, chooser = self.board, self.board.chooser
        session = DashboardTests.start(self, self.first, "A123", "green")
        phone = Phone("Desk", viewed=True, slot="test")
        b.book.saved = {phone.slot: phone}
        self.first.pending_phone = phone
        b.add_(None)
        self.pump(lambda: chooser.job is None)
        self.assertIn("Verify phone", next(iter(chooser.open_rows)).accessibilityLabel())
        self.first.last = None
        chooser.sessions_changed()
        self.assertIn("Waiting for iPhone", next(iter(chooser.open_rows)).accessibilityLabel())
        old = next(iter(chooser.open_rows))
        session.worker.is_alive.return_value = False
        self.first.tick_(None)
        with patch("preview.Session") as start:
            chooser.openTab_(old)
            start.assert_not_called()
        self.assertFalse(chooser.open_rows)
        self.assertEqual(next(iter(chooser.local_rows)).title(), "Reconnect")

    def open_test_viewer(self, phone):
        from cloud_ui import W
        self.board.open_cloud(phone, None)
        pane = self.board.current
        # These tests install a viewer by hand. Drive ticks explicitly so a
        # retry of the mocked Loading response can't unload it during setup.
        pane.timer.invalidate()
        self.pump(lambda: not pane.busy)
        pane.viewer = W.WKWebView.new()
        pane.deadline = time.time() + 60
        pane.layout()
        return pane

    def test_command_w_disconnects_focused_web_viewer_without_ending_cloud_session(self):
        from .test_mac_dashboard import tab_shortcuts
        pane = self.open_test_viewer(self.phone)
        self.assertTrue(self.window.makeFirstResponder_(pane.viewer))
        press = tab_shortcuts(self)
        press("w", 13)
        self.assertTrue(pane.disposed)
        self.assertIsNone(pane.viewer)
        self.assertEqual(self.board.panes, [self.first])
        self.assertIs(self.board.current, self.first)
        self.assertEqual(self.window.close_requests, 0)
        self.http.assert_not_called()

    def test_command_w_keeps_an_unconfirmed_cloud_start_visible(self):
        from .test_mac_dashboard import tab_shortcuts
        with patch("cloud_ui.background"):
            self.board.open_cloud(api.phones(account())[0], 15)
            pane = self.board.current
            tab_shortcuts(self)("w", 13)
            self.assertIs(self.board.current, pane)
            self.assertFalse(pane.disposed)
            self.assertIn("Waiting for start confirmation", pane.message.stringValue())
            self.http.assert_not_called()

    def test_cloud_card_hover_truncates_name_and_uses_only_this_viewers_home(self):
        from .test_mac_preview import MacTests
        board = self.board
        label = "Long name for a cloud iPhone"
        pane = self.open_test_viewer(replace(self.phone, label=label))
        tile = pane.tile
        board.toggle_(None)
        board.show(self.first)
        self.http.return_value = {"ops": ["nav.recents"]}
        pane.webView_didFinishNavigation_(pane.viewer, None)
        self.pump(lambda: bool(pane.actions))
        frame = pane.viewer.frame()
        tile.card.mouseEntered_(None)
        self.assertIsNone(tile.footer_home)
        self.assertFalse(tile.status.isHidden())
        self.assertEqual(tile.kind.stringValue(), label)
        self.assertGreater(tile.kind.cell().cellSize().width, tile.kind.frame().size.width)
        self.assertIn(label, tile.kind.toolTip())
        self.assertLess(self.a.NSMaxX(tile.tools.frame()), tile.kind.frame().origin.x)
        self.assertEqual(tile.heading.stringValue(), "studio")
        self.http.return_value = {"ops": ["nav.home"]}
        pane.fetch_buttons(pane.viewer)
        self.pump(lambda: tile.footer_home is not None)
        home = tile.footer_home
        self.assertTrue(tile.status.isHidden())
        self.assertIn(label, home.toolTip())
        self.assertEqual(pane.viewer.frame(), frame)
        self.assertIs(board.current, self.first)
        MacTests().assert_button_clickable(board.root, home)
        self.http.reset_mock()
        self.http.return_value = {"result": None}
        home.performClick_(None)
        self.pump(lambda: not pane.sending)
        self.assertIs(board.current, pane)
        self.assertTrue(board.in_grid)
        self.assertEqual(self.http.call_count, 1)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/abc/op", {"op": "nav.home", "kw": {}}))
        self.http.reset_mock()
        tile.card.mouseExited_(None)
        self.assertTrue(home.isHidden())
        self.assertFalse(tile.status.isHidden())
        self.assertEqual(tile.status.stringValue(), "Cloud · Viewer open")
        tile.card.mouseEntered_(None)
        pane.notice("Action unconfirmed")
        self.assertFalse(tile.status.isHidden())
        self.assertTrue(home.isHidden())
        pane.ended()
        board.cardHome_(home)
        self.assertIsNone(tile.footer_home)
        self.assertFalse(tile.status.isHidden())
        self.http.assert_not_called()

    def test_grid_title_home_obeys_api_and_expires_on_reconnect(self):
        from .test_mac_preview import MacTests
        board = self.board
        pane = self.open_test_viewer(self.phone)
        board.toggle.performClick_(None)
        self.http.return_value = {"ops": ["nav.recents"]}
        pane.webView_didFinishNavigation_(pane.viewer, None)
        self.pump(lambda: bool(pane.actions))
        self.assertIsNone(pane.tile.home)
        self.assertIn("unavailable", pane.tile.heading.toolTip())
        self.http.return_value = {"ops": ["nav.home"]}
        pane.fetch_buttons(pane.viewer)
        self.pump(lambda: pane.tile.home is not None)
        board.show(self.first)
        old = pane.tile.home
        MacTests().assert_button_clickable(board.root, old)
        for field in (pane.tile.kind, pane.tile.heading):
            point = field.convertPoint_toView_((self.a.NSMidX(field.bounds()), self.a.NSMidY(field.bounds())),
                                              board.root.superview())
            self.assertEqual(board.root.hitTest_(point), old)
        self.http.reset_mock()
        self.http.return_value = {"result": None}
        old.mouseEntered_(None)
        self.assertEqual(old.title(), "Home\nstudio")
        self.assertIs(board.current, self.first)
        self.http.assert_not_called()
        old.performClick_(None)
        self.pump(lambda: not pane.sending)
        self.assertEqual(self.http.call_count, 1)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/abc/op", {"op": "nav.home", "kw": {}}))
        self.assertIs(board.current, pane)
        self.assertTrue(board.in_grid)
        self.assertTrue(board.tools.isHidden())
        self.http.reset_mock()
        pane.tile.tools.performClick_(None)
        board.tools.items["reconnect"].performClick_(None)
        self.pump(lambda: not pane.busy)
        self.assertTrue(board.tools.isHidden())
        self.assertIsNone(pane.tile.home)
        self.assertEqual(pane.link.sid, "abc")
        self.assertTrue(board.in_grid)
        board.cardHome_(old)
        self.http.assert_not_called()

    def test_grid_toolbar_follows_offered_actions_and_rejects_stale_buttons(self):
        from .test_mac_preview import MacTests
        from cloud_ui import BUTTON_STYLE
        from preview_ui import apply_appearance
        board = self.board
        ios = self.open_test_viewer(self.phone)
        self.me["available"][1].update(id="phone-5A981D", session="droid", state="running")
        android = self.open_test_viewer(api.phones(self.me)[1])
        board.toggle.performClick_(None)
        tools = board.tools
        android.tile.tools.performClick_(None)
        self.assertIs(tools.pane, android)
        self.assertIn("5A981D", android.tile.tab.title())
        self.assertEqual(android.tile.heading.stringValue(), "5A981D")
        self.assertEqual(android.tile.kind.stringValue(), "Android")
        self.http.return_value = {"ops": list(BUTTON_STYLE) + ["unsupported"]}
        android.webView_didFinishNavigation_(android.viewer, None)
        self.pump(lambda: bool(android.actions))
        self.assertEqual(set(tools.items), set(BUTTON_STYLE) | {"reconnect", "end"})
        for theme, size in ((1, (382, 480)), (2, (382, 480)), (1, (980, 700))):
            apply_appearance(theme)
            self.window.setContentSize_(size)
            board.layout()
            self.assertIn("5A981D", tools.name.stringValue())
            self.assertIn("5A981D", android.tile.heading.stringValue())
            self.assertLessEqual(android.tile.heading.cell().cellSize().width, android.tile.heading.frame().size.width)
            self.assertEqual(android.tile.kind.isHidden(), size[0] > 382)
            for button in [tools.dismiss, *tools.items.values()]:
                self.assertIsNotNone(button.image())
                self.assertTrue(button.accessibilityLabel())
                MacTests().assert_button_clickable(board.root, button)
        self.http.reset_mock()
        self.http.return_value = {"result": None}
        android.phoneAction_(android.actions["nav.home"])
        self.http.assert_not_called()
        back = tools.items["nav.back"]
        back.performClick_(None)
        self.pump(lambda: not android.sending)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/droid/op", {"op": "nav.back", "kw": {}}))
        self.assertTrue(board.in_grid)
        self.http.return_value = {"ops": ["nav.home"]}
        ios.webView_didFinishNavigation_(ios.viewer, None)
        self.pump(lambda: bool(ios.actions))
        ios.tile.tools.performClick_(None)
        self.assertEqual(set(tools.items), {"nav.home", "reconnect", "end"})
        self.http.reset_mock()
        tools.invoke_(back)
        self.http.assert_not_called()
        with patch("cloud_ui.confirm") as confirm:
            tools.items["end"].performClick_(None)
            self.assertIn("studio", confirm.call_args.args[1])
        self.http.assert_not_called()
        home = tools.items["nav.home"]
        ios.ended()
        self.assertEqual(set(tools.items), {"reconnect"})
        tools.invoke_(home)
        self.http.assert_not_called()
        tools.dismiss.performClick_(None)
        self.assertTrue(board.in_grid)
        self.assertFalse(board.strip.isHidden())
        android.tile.expand.performClick_(None)
        self.assertTrue(board.showing(android))
        self.assertIs(android.viewer.superview(), android.view)

    def test_android_footer_controls_reconnect_and_late_actions(self):
        from .test_mac_preview import MacTests
        self.me["available"][1].update(session="droid", state="running")
        pane = self.open_test_viewer(api.phones(self.me)[1])
        self.http.return_value = {"ops": ["nav.home", "nav.back", "nav.recents", "screen.capture",
                                          "screen.bounds", "input.press", "raw"]}
        pane.webView_didFinishNavigation_(pane.viewer, None)
        self.pump(lambda: bool(pane.actions))
        self.assertEqual(list(pane.actions), ["nav.home", "nav.back", "nav.recents", "screen.capture"])
        self.assertIn("Saved", pane.status.stringValue())
        for item in [*pane.actions.values(), pane.refresh, pane.stop, self.board.settings_button]:
            MacTests().assert_button_clickable(self.board.root, item)
        self.http.return_value = {"result": None}
        pane.actions["nav.back"].performClick_(None)
        self.pump(lambda: not pane.sending)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/droid/op", {"op": "nav.back", "kw": {}}))
        old = pane.buttons
        self.http.reset_mock()
        with patch("cloud_ui.background") as worker:
            pane.fetch_buttons(pane.viewer)
            stale = worker.call_args.args[1]
            pane.next_check = 0
            pane.tick_(pane.timer)
            self.assertEqual(worker.call_count, 2)
            checked = worker.call_args.args[1]
            pane.refresh.performClick_(None)
            self.assertIsNone(pane.viewer)
            checked(time.time()+60, None)
            self.assertEqual(worker.call_count, 3)
            stale(old, None)
            self.assertFalse(pane.actions)
            pane.press(old, "nav.home")
            self.assertEqual(worker.call_count, 3)
            self.assertEqual(pane.link.sid, "droid")
        self.http.assert_not_called()

    def test_failed_button_lookup_leaves_video_and_reconnect_available(self):
        pane = self.open_test_viewer(self.phone)
        web = pane.viewer
        self.http.side_effect = TimeoutError()
        pane.webView_didFinishNavigation_(web, None)
        self.pump(lambda: "Controls unavailable" in pane.status.stringValue())
        self.assertIs(pane.viewer, web)
        self.assertFalse(pane.actions)
        self.assertFalse(pane.refresh.isHidden())
        self.assertTrue(pane.retry.isHidden())

    def test_embedded_webkit_click_in_tab_and_grid(self):
        """Hit the actual hosted canvas shape on a local page, including a resized grid tile."""
        import http.server
        page = b"""<!doctype html><title>T</title><style>
        body {margin:0} .standalone-watch {display:flex;height:100vh;flex-direction:column}
        .viewer-stage {display:flex;align-items:center;justify-content:center;flex:1;min-height:0}
        #phone {border:3px solid black;position:relative} #screen {display:block;width:100%;height:100%}
        .sideways #screen {position:absolute;left:50%;top:50%;transform:translate(-50%,-50%) rotate(90deg)}
        </style><main class="standalone-watch">
        <header class="standalone-watch-header">Header</header>
        <div class="viewer-toolbar"><button>Standalone control</button></div>
        <div class="viewer-stage"><span class="stage-caption">Caption</span>
        <div id="phone" style="width:60px;height:100px">
        <canvas id="screen" width="400" height="800" tabindex="0"></canvas>
        <video id="rtc" hidden></video><button id="tapstart" hidden>Play</button></div></div>
        <p class="viewer-notice" hidden>Connecting...</p></main>
        <script>document.getElementById('screen').onclick = e => {
          const r = e.target.getBoundingClientRect();
          const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
          document.title += Math.abs(x-.25)<.03 && Math.abs(y-.5)<.03 ? '1' : 'miss';
        };</script>"""
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        self.enterContext(patch.dict(api.VIEWERS, ios=origin))
        self.check.return_value = api.Viewer(origin + "/", time.time()+200)
        self.http.return_value = {"ops": ["nav.home", "nav.recents", "input.keyboard", "device.rotate",
                                          "device.wake", "screen.capture", "input.keys"]}
        self.board.open_cloud(self.phone, 15)
        pane = self.board.current
        self.pump(lambda: pane.viewer is not None)
        web = pane.viewer
        self.assertFalse(web.configuration().websiteDataStore().isPersistent())
        self.pump(lambda: web.title() == "T" and bool(pane.actions))
        self.assertEqual(set(pane.actions), set(self.http.return_value["ops"]) - {"input.keys"})
        from .test_mac_preview import MacTests
        for button in [*pane.actions.values(), pane.refresh, pane.stop]:
            MacTests().assert_button_clickable(self.board.root, button)
            self.assertFalse(self.a.NSIntersectsRect(button.frame(), web.frame()))
            self.assertTrue(button.accessibilityLabel())
        self.assertEqual(pane.actions["nav.home"].title(), "Home")
        self.assertEqual(pane.refresh.title(), "Reconnect")
        self.http.assert_called_once_with("GET", "/sessions/abc/ops", token="private", timeout=10)
        self.http.reset_mock()

        def evaluate(script):
            data = []
            web.evaluateJavaScript_completionHandler_(script, lambda result, error: data.append((result, error)))
            self.pump(lambda: bool(data))
            self.assertIsNone(data[0][1])
            return data[0][0]

        self.assertTrue(evaluate("""['.standalone-watch-header','.viewer-toolbar','.stage-caption']
                     .every(s=>getComputedStyle(document.querySelector(s)).display==='none')"""))
        self.assertEqual(evaluate("getComputedStyle(document.querySelector('#phone')).borderTopWidth"), "0px")
        local = self.first.controls = Mock()
        self.addCleanup(setattr, self.first, "controls", None)
        for grid, expected in [(False, "T1"), (True, "T11")]:
            if grid:
                self.board.toggle.performClick_(None)
                self.board.show(self.first)
                self.assertFalse(pane.tile.header.selected)
            self.assertEqual(web.superview(), pane.tile.card if grid else pane.view)
            w, h = web.bounds().size
            width = min(w, h / 2)
            self.pump(lambda: abs(evaluate("document.querySelector('#screen').getBoundingClientRect().width")
                                  - width) < 1)
            point = web.convertPoint_toView_((w / 2 - width / 4, h / 2), None)
            target = self.board.root.hitTest_(point)
            self.assertIs(target, web)
            # The test window stays offscreen. Deliver to AppKit's hit-tested
            # responder, then observe a real DOM click in WebKit.
            for kind, send in ((self.a.NSEventTypeLeftMouseDown, target.mouseDown_),
                               (self.a.NSEventTypeLeftMouseUp, target.mouseUp_)):
                event = self.a.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                    kind, point, 0, time.monotonic(), self.window.windowNumber(), None, 0, 1, 1.0)
                send(event)
            self.pump(lambda: web.title() == expected)
            self.assertIs(self.board.current, pane)
            self.assertTrue(pane.tile.header.selected)
            self.assertFalse(self.first.tile.header.selected)
        self.assertTrue(self.board.in_grid)
        self.board.toggle.performClick_(None)
        self.assertFalse(pane.view.isHidden())
        self.assertIs(web.superview(), pane.view)
        evaluate("document.querySelector('#phone').classList.add('sideways')")
        self.pump(lambda: abs(evaluate("document.querySelector('#screen').getBoundingClientRect().width")
                              - web.bounds().size.width) < 1)
        self.assertTrue(evaluate("""document.querySelector('.viewer-notice').hidden = false;
                  document.querySelector('#tapstart').hidden = false;
                  ['.viewer-notice','#tapstart'].every(s=>document.querySelector(s).clientHeight>0)"""))
        self.assertTrue(local.release.called)
        self.assertEqual({call[0] for call in local.mock_calls}, {"release"})
        self.http.assert_not_called()
        self.http.return_value = {"result": None}
        home = pane.actions["nav.home"]
        home.performClick_(None)
        self.pump(lambda: not pane.sending)
        self.assertEqual(self.http.call_args.args, ("POST", "/sessions/abc/op", {"op": "nav.home", "kw": {}}))
        self.http.reset_mock()
        self.board.show(self.first)
        pane.phoneAction_(home)
        self.board.toggle.performClick_(None)
        self.board.show(pane)
        pane.phoneAction_(home)
        self.http.assert_not_called()
        self.board.toggle.performClick_(None)
        self.http.return_value = {"ops": ["nav.recents"]}
        pane.refresh.performClick_(None)
        self.pump(lambda: pane.viewer is not web and bool(pane.actions))
        self.assertEqual(set(pane.actions), {"nav.recents"})
        pane.phoneAction_(home)
        self.http.assert_called_once_with("GET", "/sessions/abc/ops", token="private", timeout=10)
        self.assertEqual(pane.link.sid, "abc")
        pane.ended()
        self.assertFalse(pane.actions)
        self.assertTrue(pane.refresh.isHidden())
