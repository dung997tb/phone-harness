"""Phone Harness Cloud for BetterMirroring. No CLI session selection or Bluetooth."""
import base64
from dataclasses import dataclass, field, replace
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

# Use the same client from the source checkout and the frozen macOS app.
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from phone_harness import cloud

AUTH_LOCK = threading.Lock()
# Trust only the hosted viewer origins. Cloud supplies each signed URL at runtime.
VIEWERS = {"ios": cloud.API, "android": "https://live.phone-harness.com"}
ENDED_STATES = ("ended", "closing", "closed")


class Problem(Exception):
    """A message safe for display. Never surface raw API errors or viewer URLs."""


class SignInRequired(Problem):
    def __init__(self):
        super().__init__("Sign in to Phone Harness Cloud. This also signs in the CLI on this Mac.")


class Ended(Problem):
    pass


@dataclass(frozen=True)
class Phone:
    uid: str = field(repr=False)
    platform: str
    id: str = field(repr=False)
    label: str = field(repr=False)
    state: str
    sid: str | None = field(repr=False)
    temporary: bool = False

    @property
    def key(self):
        return self.uid, self.platform, self.id, self.temporary

    @property
    def available(self):
        if self.sid:
            return True
        if self.platform == "ios":
            return self.state == "available"
        return self.state in ("stored", "empty", "new")

    @property
    def system(self):
        return "iPhone" if self.platform == "ios" else "Android"

    @property
    def detail(self):
        if self.platform == "ios":
            return self.system
        return "Temporary" if self.temporary else "Saved"

    def display_code(self, sid=None):
        # A temporary emulator has no device/profile ID. Its session may
        # have been created after the catalog entry was read.
        identifier = (sid or self.sid or "") if self.temporary else self.id
        return identifier[-6:] or self.detail

    def display_name(self, sid=None):
        return f"{self.label} · {self.display_code(sid)}"

    def matches(self, session):
        if session.get("platform") != self.platform:
            return False
        if self.temporary:
            # Missing identity fields alone are insufficient evidence of a temporary phone.
            return (session.get("kind") == "emulator" and "profile" in session
                    and session["profile"] is None and cloud._session_on_entry({"temporary": True}, session))
        key = "device_id" if self.platform == "ios" else "profile"
        return session.get(key) == self.id


def session_ended(info):
    return info.get("state") in ENDED_STATES or info.get("close_requested") is not None


def phones(me, sessions=()):
    rows = []
    for item in cloud._catalog(me):
        platform = item.get("platform")
        if (platform, item.get("kind")) not in (("ios", "device"), ("android", "emulator")):
            continue
        if item.get("temporary"):
            if platform != "android":
                continue
            fresh = Phone(me["uid"], platform, "", "Android", "new", None, temporary=True)
            if sessions is None:
                rows.append(replace(fresh, state="refresh to check"))
                continue
            running = [replace(fresh, sid=s["id"], state=s.get("state") or "running") for s in sessions
                       if s.get("id") and fresh.matches(s) and not session_ended(s)]
            rows.extend(running or [fresh])
        elif item.get("id"):
            label = (item.get("label") or "iPhone") if platform == "ios" else "Android"
            rows.append(Phone(me["uid"], platform, item["id"], label,
                              item.get("state") or "unavailable", item.get("session")))
    return sorted(rows, key=lambda p: (p.platform != "ios", p.temporary, p.label.casefold()))


def live_sessions(token):
    # The temporary catalog entry has no ID or session. Look up running
    # sessions before offering a paid start, including after a tab was closed.
    sessions = cloud._api("GET", "/sessions", token=token, timeout=12)
    if not isinstance(sessions, list) or not all(isinstance(s, dict) for s in sessions):
        raise Problem("Couldn’t check running sessions. Open + and refresh.")
    return sessions


MINUTES_KEY = "BetterMirroringCloudMinutes"


def parse_minutes(value):
    """Validate the input format only. Cloud checks the deadline at admission."""
    text = str(value).strip()
    if not text.isascii() or not text.isdecimal():
        return None
    try:
        minutes = int(text)
        str(minutes * 60)  # The JSON encoder must be able to write timeout_seconds.
    except ValueError:
        return None
    return minutes if minutes > 0 else None


def cli_minutes():
    minutes = parse_minutes(cloud.config.get("cloud.minutes"))
    if minutes is None:
        raise Problem("Check cloud.minutes in the Phone Harness CLI.")
    return minutes


def duration():
    if sys.platform == "darwin":
        from Foundation import NSUserDefaults
        override = parse_minutes(NSUserDefaults.standardUserDefaults().stringForKey_(MINUTES_KEY))
        if override is not None:
            return override
    return cli_minutes()


def account_token():
    with AUTH_LOCK:
        token = cloud._bearer(required=False)
        if not token:
            raise SignInRequired()
        return token


def account():
    token = account_token()
    try:
        me = cloud._api("GET", "/me", token=token, timeout=12)
    except cloud.CloudError as error:
        if error.status != 401:
            raise
        with AUTH_LOCK:
            token = cloud._bearer(required=False, force_refresh=True)
        if not token:
            raise SignInRequired()
        me = cloud._api("GET", "/me", token=token, timeout=12)
    if not me.get("uid"):
        raise SignInRequired()
    return me, token


def catalog():
    me, token = account()
    sessions = None
    if any(item.get("temporary") for item in cloud._catalog(me)):
        try:
            sessions = live_sessions(token)
        except (Problem, cloud.CloudError, OSError, ValueError):
            pass  # Leave temporary starts disabled. Saved phones remain usable.
    return phones(me, sessions), duration()


def uses_api_key():
    return bool(os.environ.get("PHONE_HARNESS_API_KEY"))


def login_stamp():
    """Detect a CLI login change without copying credentials into the UI."""
    try:
        saved = cloud._auth_path().stat()
    except FileNotFoundError:
        return None
    except OSError:
        raise Problem("Couldn’t read the CLI login on this Mac.") from None
    return saved.st_ino, saved.st_mtime_ns


def sign_out(expected):
    with AUTH_LOCK:
        if uses_api_key():
            raise Problem("Access comes from PHONE_HARNESS_API_KEY. Remove it from the app environment to sign out.")
        if expected != login_stamp():
            raise Problem("The CLI login changed. Refresh before signing out.")
        # Same token revocation, credential removal and telemetry unlink as
        # phone-harness cloud logout. Leave the CLI session selection intact.
        cloud._logout(None)
        if login_stamp() is not None:
            raise Problem("Couldn’t confirm sign-out. Refresh to check the CLI login.")


def sign_in(cancel, present):
    """The CLI's Clerk device flow. Approval stays in the user's default browser."""
    if uses_api_key():
        raise Problem("Remove PHONE_HARNESS_API_KEY from the app environment to use browser sign-in.")
    before = login_stamp()
    issuer, client = cloud._oauth()
    status, grant = cloud._form_post(issuer + "/oauth/device_authorization", {
        "client_id": client, "scope": "openid profile email offline_access"})
    if status != 200 or not grant.get("device_code"):
        raise Problem("Couldn’t start sign-in. Try again.")
    url = grant.get("verification_uri_complete") or grant["verification_uri"]
    if urlsplit(url).scheme != "https":
        raise Problem("Invalid sign-in page.")
    present(url, grant["user_code"])
    interval = max(1, int(grant.get("interval") or 5))
    deadline = time.monotonic() + int(grant.get("expires_in") or 600)
    while time.monotonic() < deadline and not cancel.wait(interval):
        status, result = cloud._form_post(issuer + "/oauth/token", {
            "client_id": client, "device_code": grant["device_code"],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        if status == 200 and result.get("access_token"):
            me = cloud._api("GET", "/me", token=result["access_token"], timeout=12)
            with AUTH_LOCK:
                if not cancel.is_set() and me.get("uid"):
                    if login_stamp() != before:
                        raise Problem("The CLI login changed. Refresh to use the current account.")
                    cloud._store_tokens(result, email=me.get("email"))
            return
        if result.get("error") == "slow_down":
            interval += 5
        elif result.get("error") != "authorization_pending":
            raise Problem("Sign-in wasn’t approved. Try again.")
    if not cancel.is_set():
        raise Problem("Sign-in expired. Try again.")


def session_path(sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", sid):
        raise Problem("Invalid cloud session. Refresh the phone list.")
    return "/sessions/" + sid


def viewer_allowed(url, platform):
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return not parts.fragment and f"{parts.scheme}://{parts.netloc}" == VIEWERS.get(platform)


def valid_deadline(value):
    return type(value) in (float, int) and math.isfinite(value) and value > time.time()


@dataclass(frozen=True)
class Viewer:
    url: str = field(repr=False)
    expires: float


def interval(seconds):
    minutes, seconds = divmod(seconds, 60)
    if not minutes:
        return f"{seconds}s"
    return f"{minutes}m {seconds}s" if seconds else f"{minutes}m"


@dataclass(frozen=True)
class Loading:
    text: str

    @classmethod
    def from_session(cls, info):
        if info.get("reconnecting"):
            return cls("Reconnecting…")
        progress = info.get("progress")
        if not isinstance(progress, dict):
            progress = {}
        queued = progress.get("phase") == "queued"
        position = progress.get("queue_position")
        eta = progress.get("eta_seconds")
        age = info.get("age_s")
        stage = "In queue" if queued else "Starting…"
        if queued and type(position) is int and position > 0:
            stage = f"#{position} in queue"
        if not progress.get("still_starting") and type(eta) is int and eta > 0:
            return cls(f"{stage} · About {interval(eta)} left")
        if not queued and (progress.get("still_starting") or (type(eta) is int and eta == 0)):
            stage = "Still starting…"
        if type(age) is int and age > 0:
            return cls(f"{stage} · {interval(age)} elapsed")
        return cls(stage)


# Only named, single-action operations can become phone buttons. In
# particular, input.keys does not promise support for any hardware key.
BUTTON_OPS = frozenset(("nav.home", "nav.back", "nav.recents", "device.wake",
                        "input.keyboard", "screen.capture", "device.rotate"))
ORIENTATIONS = ("portrait", "landscape_left", "landscape_right")


@dataclass(frozen=True)
class PhoneButtons:
    """Snapshot of one verified viewer. Never follow a replacement tab or CLI selection."""
    uid: str = field(repr=False)
    sid: str = field(repr=False)
    token: str = field(repr=False)
    expires: float
    offered: frozenset[str]

    def press(self, op, direction=None):
        if op not in BUTTON_OPS or op not in self.offered:
            raise Problem("Button unavailable.")
        args = {}
        if op == "device.rotate":
            if direction not in ORIENTATIONS:
                raise Problem("Choose an orientation.")
            args["to"] = direction
        token = self.token
        if token != account_token():
            me, token = account()
            if me["uid"] != self.uid:
                raise Problem("Account changed. Reconnect.")
        if not valid_deadline(self.expires):
            raise Problem("Viewer expired. Reconnect.")
        # Never replay an input after an ambiguous network failure.
        reply = cloud._api("POST", session_path(self.sid) + "/op", {"op": op, "kw": args},
                           token=token, timeout=240 if op == "device.rotate" else 60)
        if not isinstance(reply, dict) or "result" not in reply:
            raise Problem("Action unconfirmed.")
        if op == "screen.capture":
            result = reply["result"]
            encoded = result.get("png_b64") if isinstance(result, dict) else None
            if not isinstance(encoded, str) or len(encoded) > 12 * 1024 * 1024:
                raise Problem("Invalid screenshot.")
            try:
                png = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise Problem("Invalid screenshot.") from None
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise Problem("Invalid screenshot.")
            return png


class Connection:
    """One account, catalog ID and session per connection. Tabs can replace connections."""
    def __init__(self, phone):
        self.phone = phone
        self.sid = phone.sid
        self._token = None

    def _check_account(self):
        me, token = account()
        if me["uid"] != self.phone.uid:
            raise Problem("Account changed. Switch back in the CLI to manage this session.")
        self._token = token
        return me

    def open(self, minutes):
        me = self._check_account()
        sessions = live_sessions(self._token) if self.phone.temporary else None
        available = [p for p in phones(me, sessions) if p.key == self.phone.key and p.sid == self.sid]
        if len(available) != 1 or not available[0].available:
            raise Problem("This phone changed. Refresh the list and choose it again.")
        if self.sid:
            session_path(self.sid)
            return
        if type(minutes) is not int or minutes < 1 or minutes != duration():
            raise Problem("Session length changed. Refresh the phone list.")
        entry = {"platform": self.phone.platform, "id": self.phone.id, "temporary": self.phone.temporary,
                 "kind": "device" if self.phone.platform == "ios" else "emulator"}
        request = uuid.uuid4().hex
        try:
            created = cloud._api("POST", "/sessions", cloud._create_body(entry, minutes * 60),
                                 token=self._token, headers={"Idempotency-Key": request})
        except cloud.CloudError as error:
            if error.status in (400, 422):
                reason = str(error.body.get("error", "")).lower()
                if any(word in reason for word in ("timeout", "deadline", "duration", "session length")):
                    raise Problem("Cloud declined this length. Choose fewer minutes in Settings → Cloud.") from None
                # A generic rejection can also be about the selected phone.
                raise Problem("Cloud declined this start. Check the phone and the length in Settings → Cloud.") from None
            raise
        except (OSError, ValueError):
            # A lost response can mean a billable start. Never repeat the POST.
            try:
                created = cloud._api("GET", "/sessions/requests/" + request, token=self._token, timeout=12)
            except Exception:
                raise Problem("Start unconfirmed. Open + and refresh to check for a running session.") from None
        session_path(created.get("id"))
        self.sid = created["id"]

    def _session(self):
        if self._token != account_token():
            self._check_account()
        try:
            info = cloud._api("GET", session_path(self.sid), token=self._token, timeout=12)
        except cloud.CloudError as error:
            if error.status in (404, 410):
                raise Ended("Cloud session ended.") from None
            if error.status == 401:
                self._token = None
            raise
        if info.get("id") != self.sid or not self.phone.matches(info):
            raise Problem("Couldn’t verify this phone. Open + and refresh.")
        if session_ended(info):
            raise Ended("Cloud session ended.")
        return info

    def check(self, need_viewer):
        info = self._session()
        if info.get("state") == "provisioning" or info.get("reconnecting"):
            return Loading.from_session(info)
        if info.get("state") != "ready":
            raise Problem("Phone unavailable. Retry or end the session.")
        expiry = info.get("expires_at")
        if type(expiry) not in (float, int) or not math.isfinite(expiry):
            raise Problem("Missing session deadline. Open + and refresh.")
        if expiry <= time.time():
            raise Ended("Cloud session ended.")
        if not need_viewer:
            return info["expires_at"]
        grant = cloud._api("GET", session_path(self.sid) + "/owner-viewer", token=self._token, timeout=18)
        if (not viewer_allowed(grant.get("url"), self.phone.platform)
                or not valid_deadline(grant.get("expires_at")) or grant["expires_at"] > info["expires_at"]):
            raise Problem("Couldn’t verify the cloud viewer. Retry or end the session.")
        return Viewer(grant["url"], grant["expires_at"])

    def buttons(self, expires):
        # Called independently after the owner viewer opens. The video
        # stays available even if this optional catalogue cannot be read.
        token = self._token
        if not token or not valid_deadline(expires):
            raise Problem("Viewer expired. Reconnect.")
        reply = cloud._api("GET", session_path(self.sid) + "/ops", token=token, timeout=10)
        ops = reply.get("ops") if isinstance(reply, dict) else None
        if not isinstance(ops, list) or not all(isinstance(op, str) for op in ops):
            raise Problem("Controls unavailable.")
        return PhoneButtons(self.phone.uid, self.sid, token, expires, BUTTON_OPS.intersection(ops))

    def end(self):
        try:
            self._session()
            cloud._api("DELETE", session_path(self.sid), token=self._token, timeout=15)
        except Ended:
            return
        except cloud.CloudError as error:
            if error.status not in (404, 410):
                raise


def explain(error):
    if isinstance(error, Problem):
        return str(error)
    if isinstance(error, cloud.CloudError):
        if error.status == 401:
            return str(SignInRequired())
        if error.status == 409:
            return "Phone busy or session changing. Refresh and try again."
        if error.status in (402, 403, 429):
            return "Check access, credits and session limits in Phone Harness Cloud."
    return "Couldn’t reach Phone Harness Cloud. Check your connection and retry."
