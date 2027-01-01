"""`phone-harness cloud imessage` and the `send_imessage` / `list_imessages`
helpers, against a fake iMessage API and a fake control URL.

No network, no phone, nobody's messages. The fake API answers in the shapes of
phone-cloud's iMessage contract (PHO-483, v2) and keeps every request the CLI
sent, so a test can check the body, the bearer and the Idempotency-Key. A fake
PostHog keeps every event the CLI sends, so a test can check that none of them
holds a recipient, a text, a webhook address or a message's id.

    python -m unittest discover tests -p test_imessage.py
"""
import contextlib
import http.client
import inspect
import io
import itertools
import json
import os
import queue
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

SRC = str(Path(__file__).resolve().parents[1] / "src")
SUPPORT = str(Path(__file__).resolve().parent / "support")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
if SUPPORT not in sys.path:
    sys.path.insert(0, SUPPORT)
import browser_recorder
browser_recorder.install()

from phone_harness import cloud, imessage, run, telemetry, transport  # noqa: E402
from phone_harness.remote import Remote  # noqa: E402
from phone_harness.transport import Unsupported  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = "pck_imessage_test"
IPHONE, SECOND = "iph-0a1b2c3d4e", "iph-5f6a7b8c9d"
LABEL = "Front desk"
# Made-up people. Each word below is one no event may ever hold.
NUMBER = "+14155550123"
EMAIL = "pat@example.com"
SENTENCE = "The heron lands at nine tonight"
REPLY_FROM = "+14155550188"
REPLY = "Copy that, the pond at nine"
WEBHOOK = "https://example.com/hooks/imessage"
SECRET = "whsec_0123456789abcdef0123456789abcdef"
# What telemetry never holds, iMessage or not: the account's key and a
# webhook's signing secret.
CREDENTIALS = (KEY, SECRET, "whsec_")
MARK = "\u2713"                     # the check mark only a delivery gets


def status_object(device, **over):
    """A phone's iMessage status as the API shows it."""
    now = time.time()
    return {"device_id": device, "enabled": True, "state": "ready", "detail": None, "paused": None,
            "setup": {"paired": True, "paired_at": now - 90000, "last_heartbeat_at": None,
                      "last_inbound_at": now - 90, "last_sent_at": now - 210},
            "webhook": {"url": None, "secret_set": False},
            "limits": {"new_contacts_per_day": 25, "new_contacts_per_hour": 10,
                       "sends_per_day": 1000, "sends_per_recipient_per_minute": 30},
            "usage": {"sends_today": 3, "new_contacts_today": 1, "new_contacts_this_hour": 0},
            "retention_days": 30, **over}


def switched_off(device):
    """The status of a phone Phone Harness has not switched iMessage on for."""
    off = status_object(device, enabled=False, state="not_enabled",
                        detail="iMessage is not switched on for this phone.",
                        usage={"sends_today": 0, "new_contacts_today": 0, "new_contacts_this_hour": 0})
    off["setup"].update(paired=False, paired_at=None, last_inbound_at=None, last_sent_at=None)
    return off


def outbound(n, device, to, text, status="delivered", reason=None, age=0.0):
    made = time.time() - age
    return {"id": "msg_" + f"{n:024x}", "device_id": device, "direction": "outbound", "to": to, "text": text,
            "characters": len(text), "status": status, "reason": reason, "created_at": made,
            "sent_at": None if status in ("failed", "queued") else made + 1,
            "delivered_at": made + 3 if status == "delivered" else None}


def inbound(n, device, sender, text, own=False, age=0.0):
    made = time.time() - age
    return {"id": "msg_" + f"{n:024x}", "device_id": device, "direction": "inbound", "from": sender,
            "text": text, "characters": len(text), "status": "received", "own": own, "created_at": made,
            "received_at": made}


NO_SESSION = {"error": "Start a session on this iPhone first", "code": "no_session"}
NOT_ENABLED = {"error": "iMessage is not switched on for this iPhone", "code": "imessage_not_enabled"}
BUSY = (503, {"error": "Too many messages are being sent right now", "code": "imessage_busy",
              "retry_after_seconds": 1}, {"Retry-After": "1"})
# What the API from before the long-poll (production today) answers a read
# with `wait`, word for word, and what one with the long-poll says instead.
TAKES_ONLY = {"error": "the query may hold limit, cursor, direction and since", "code": "bad_request"}
TAKES_WAIT = {"error": "the query may hold limit, cursor, direction, since and wait", "code": "bad_request"}
TOO_MANY_WAITS = (429, {"error": "Too many reads are waiting for messages at once", "code": "too_many_waits"},
                  {"Retry-After": "2"})


class FakeApi(BaseHTTPRequestHandler):
    """GET /me, the session routes a start needs, and a phone's iMessage routes:
    GET/PUT .../imessage, POST .../imessage/setup, POST/GET .../imessage/messages,
    POST .../imessage/request and POST .../imessage/webhook/test."""
    valid = set()
    requests = []             # (method, path, headers with lowercase names, body, query)
    phones = {}               # device id -> label, in catalog order
    settings = {}             # device id -> its status object
    history = {}              # device id -> [message], oldest first
    keys = {}                 # Idempotency-Key -> (body, message)
    sessions = {}             # sid -> (device id, session)
    refuse = []               # (status, body[, headers]): what the next sends or setups answer, one each
    fail = None               # (status, body[, headers]): what the next request to an iMessage route answers
    drop = 0                  # the next N sends are made, and then never answered
    lose = 0                  # the next N sends are never answered, and not made either
    cut = 0                   # the next N reads of the history are cut off with no answer
    waits = False             # True: the history takes `wait`, the long-poll; False: production today
    arrived = threading.Condition()     # held while the history changes; notified when it has
    test = 0                  # which test this is: a read still waiting from an earlier one gives up
    held = []                 # the query of each read that waits, once it knows where it waits from
    outcome = ("delivered", None)       # status and reason of a send that is made
    live = True               # False: an API from before iMessage; its routes are 404s
    needs_session = False     # True: a send or a setup with no session running answers 409 no_session
    secrets = 0               # signing secrets made so far
    hook_answer = {}          # what a webhook test answers, but for its event
    control_url = "http://127.0.0.1:1"

    def log_message(self, *a):
        pass

    def _send(self, status, body, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        c = FakeApi
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        url = urllib.parse.urlsplit(self.path)
        path, query, method = url.path, dict(urllib.parse.parse_qsl(url.query)), self.command
        c.requests.append((method, path, {k.lower(): v for k, v in self.headers.items()}, body, query))
        if self.headers.get("Authorization", "")[7:] not in c.valid:
            return self._send(401, {"error": "bad or missing bearer token"})
        parts = path.strip("/").split("/")
        if path == "/me":
            phones = [{"platform": "ios", "kind": "device", "id": device, "label": label, "state": "available",
                       "imessage": {"enabled": c.settings[device]["enabled"],
                                    "state": c.settings[device]["state"]}}
                      for device, label in c.phones.items()]
            saved = {"platform": "android", "kind": "emulator", "id": "prof-1", "label": "Saved phone",
                     "state": "stored"}
            return self._send(200, {"uid": "u1", "email": "dev@example.com", "available": phones + [saved]})
        if parts[0] == "sessions":
            return self._session(method, parts, body or {})
        if parts[:2] == ["me", "devices"] and parts[3:4] == ["imessage"] and c.live:
            if c.fail:
                (status, payload, *headers), c.fail = c.fail, None
                return self._send(status, payload, headers[0] if headers else None)
            if parts[2] not in c.phones:
                return self._send(404, {"error": "No such assigned iPhone"})
            return self._imessage(method, parts[2], parts[4:], body, query)
        return self._send(404, {"error": f"no route {method} {path}"})

    def _session(self, method, parts, body):
        c = FakeApi
        if method == "POST" and len(parts) == 1:
            sid = f"s{len(c.sessions) + 1:03d}"
            c.sessions[sid] = (body.get("device_id"), {
                "id": sid, "state": "ready", "platform": "ios", "kind": "device", "device": "iPhone",
                "profile": "iphone-" + sid, "billing_mode": "disabled",
                "expires_at": time.time() + body.get("timeout_seconds", 900),
                "control": {"url": c.control_url, "token": "ct_1"}})
            return self._send(200, {"id": sid, "state": "provisioning"})
        if method == "GET" and len(parts) == 1:
            return self._send(200, [session for _device, session in c.sessions.values()])
        if len(parts) == 2 and parts[1] in c.sessions:
            if method == "DELETE":
                del c.sessions[parts[1]]
                return self._send(200, {})
            return self._send(200, c.sessions[parts[1]][1])
        return self._send(404, {"error": "No such session"})

    def _refused(self, device):
        """What a send or a setup is refused with before the phone is asked, if anything."""
        c = FakeApi
        if c.refuse:
            status, payload, *headers = c.refuse.pop(0)
            return status, payload, (headers[0] if headers else None)
        if not c.settings[device]["enabled"]:
            return 403, NOT_ENABLED, None       # the switch: status, history and settings still answer
        if c.needs_session and device not in [held for held, _session in c.sessions.values()]:
            return 409, {**NO_SESSION, "device_id": device}, None
        return None

    def _imessage(self, method, device, tail, body, query):
        c = FakeApi
        if not tail and method == "GET":
            return self._send(200, c.settings[device])
        if not tail and method == "PUT":
            return self._configure(device, body or {})
        if tail == ["setup"] and method == "POST":
            refused = self._refused(device)
            if refused:
                return self._send(*refused)
            c.settings[device]["state"] = "ready"
            c.settings[device]["setup"]["paired"] = True
            return self._send(200, c.settings[device])
        if tail == ["messages"] and method == "POST":
            return self._post(device, body or {})
        if tail == ["messages"] and method == "GET":
            return self._read(device, query)
        if tail == ["request"] and method == "POST":
            return self._request(device, body)
        if tail == ["webhook", "test"] and method == "POST":
            return self._test(device, body)
        return self._send(404, {"error": f"no route {method} {self.path}"})

    def _request(self, device, body):
        """Ask for iMessage on a phone: 202 for a request made now, 200 for one already pending."""
        c = FakeApi
        found = c.settings[device]
        if not isinstance(body, dict) or set(body) - {"note"}:
            return self._send(400, {"error": "Unknown field", "code": "bad_request"})
        note = body.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > 500):
            return self._send(400, {"error": "A note is at most 500 characters", "code": "bad_request"})
        if found["enabled"]:
            return self._send(409, {"error": "iMessage is already switched on for this iPhone",
                                    "code": "imessage_already_enabled"})
        if found.get("request"):
            return self._send(200, found)
        found.update(request={"requested_at": time.time(), "note": note},
                     detail="iMessage was requested for this phone, and Phone Harness has not answered yet.")
        return self._send(202, found)

    def _test(self, device, body):
        """One test event to the phone's webhook, and what became of it."""
        c = FakeApi
        found = c.settings[device]
        if body is not None:
            return self._send(400, {"error": "A webhook test takes no body", "code": "bad_request"})
        if not found["enabled"]:
            return self._send(403, NOT_ENABLED)
        if not found["webhook"]["url"]:
            return self._send(409, {"error": "This iPhone has no webhook", "code": "no_webhook"})
        now = time.time()
        event = {"id": "evt_" + "7" * 24, "type": "webhook.test", "created_at": now, "device_id": device,
                 "test": True, "message": {"id": "msg_test", "direction": "inbound", "from": "+15555550100",
                                           "text": "Phone Harness test event. Your code is 123456.",
                                           "characters": 47, "own": False, "received_at": now}}
        return self._send(200, {**c.hook_answer, "event": event})

    def _configure(self, device, body):
        c = FakeApi
        if not c.settings[device]["enabled"] and body != {"webhook_url": None}:
            return self._send(403, NOT_ENABLED)     # the gate: only removing a webhook gets past it
        hook = c.settings[device]["webhook"]
        made = None
        if "webhook_url" in body:
            url = body["webhook_url"]
            if url is None:
                hook.update(url=None, secret_set=False)
            elif not str(url).startswith("https://"):
                return self._send(400, {"error": "A webhook address must start with https://",
                                        "code": "bad_webhook_url"})
            else:
                made = None if hook["secret_set"] else True       # another address keeps the secret
                hook.update(url=url, secret_set=True)
        if body.get("rotate_webhook_secret"):
            if not hook["url"]:
                return self._send(400, {"error": "Set a webhook address first", "code": "bad_request"})
            made = True
        if made:
            c.secrets += 1
        return self._send(200, {**c.settings[device],
                                "webhook": {**hook, **({"secret": SECRET + str(c.secrets)} if made else {})}})

    def _post(self, device, body):
        c = FakeApi
        if c.lose:
            c.lose -= 1
            self.close_connection = True
            return None                 # as when the request is cut off on its way
        key = self.headers.get("Idempotency-Key")
        if set(body) - {"to", "text", "wait", "wait_seconds"}:
            return self._send(400, {"error": "Unknown field", "code": "bad_request"})
        if "wait" in body and "wait_seconds" in body:
            return self._send(400, {"error": "Give wait or wait_seconds, not both", "code": "bad_request"})
        if not isinstance(body.get("to"), str) or not body["to"].strip():
            return self._send(400, {"error": "That is not a phone number or an email address",
                                    "code": "bad_recipient"})
        if not isinstance(body.get("text"), str) or not 1 <= len(body["text"]) <= 4000:
            return self._send(400, {"error": "A message is 1 to 4,000 characters", "code": "bad_text"})
        if body.get("wait", "sent") not in ("sent", "delivered"):
            return self._send(400, {"error": 'wait is "sent" or "delivered"', "code": "bad_wait"})
        wait = body.get("wait_seconds", 0)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not 0 <= wait <= 30:
            return self._send(400, {"error": "wait_seconds is 0 to 30", "code": "bad_wait"})
        if key in c.keys:               # a repeat is answered whatever else is true by now
            sent, message = c.keys[key]
            if sent != body:
                return self._send(409, {"error": "That Idempotency-Key was used with a different message",
                                        "code": "idempotency_conflict"})
        else:
            refused = self._refused(device)
            if refused:
                return self._send(*refused)
            message = self.make(device, body)
            if key:
                c.keys[key] = (body, message)
        if c.drop:
            c.drop -= 1
            self.close_connection = True
            return None                 # made, and the answer never arrives
        return self._send(200, self.answered(message, body))

    @staticmethod
    def answered(message, body):
        """What a send answers. By default that is the message as the phone hands
        it to Messages, `sent`, and the history has how it went on: its delivery
        is reported after. A send that waits for the delivery answers with how
        it ended."""
        if body.get("wait") == "delivered" or body.get("wait_seconds") or message["status"] != "delivered":
            return message
        return {**message, "status": "sent", "delivered_at": None}

    @staticmethod
    def make(device, body):
        """Send one: the message as the API answers with it, now in the phone's history."""
        c = FakeApi
        status, reason = c.outcome
        with c.arrived:
            message = outbound(sum(len(rows) for rows in c.history.values()) + 1, device, body["to"], body["text"],
                               status, reason)
            c.history[device].append(message)
            c.arrived.notify_all()
        return message

    def _read(self, device, query):
        c = FakeApi
        if set(query) - {"limit", "cursor", "direction", "since", *(["wait"] if c.waits else [])}:
            return self._send(400, TAKES_WAIT if c.waits else TAKES_ONLY)
        if c.cut:
            c.cut -= 1
            self.close_connection = True
            return None                 # as when the API restarts with the read in flight
        if "wait" in query:
            return self._wait(device, query)
        rows = list(reversed(c.history[device])) if c.settings[device]["enabled"] else []
        if query.get("direction"):
            rows = [row for row in rows if row["direction"] == query["direction"]]
        if query.get("since"):
            rows = [row for row in rows if row["created_at"] > float(query["since"])]
        start, limit = int(query.get("cursor") or 0), int(query.get("limit") or 50)
        if not 1 <= limit <= 100:
            return self._send(400, {"error": "limit is 1 to 100", "code": "bad_request"})
        more = start + limit < len(rows)
        return self._send(200, {"messages": rows[start:start + limit],
                                "next_cursor": str(start + limit) if more else None})

    def _wait(self, device, query):
        """The long-poll: the oldest `limit` messages made after `since` (with
        none, after the newest one now), newest first, as soon as there is
        one, or none once `wait` seconds have gone by; and `next_since`."""
        c = FakeApi
        try:
            wait, limit = float(query["wait"]), int(query.get("limit") or 50)
        except ValueError:
            wait = limit = -1
        if "cursor" in query or not 0 <= wait <= 30 or not 1 <= limit <= 100:
            return self._send(400, {"error": "wait is 0 to 30 seconds and takes no cursor; limit is 1 to 100",
                                    "code": "bad_request"})
        with c.arrived:
            test = c.test

            def mine():
                rows = c.history[device] if c.settings[device]["enabled"] else []
                return [row for row in rows if row["direction"] == query.get("direction", row["direction"])]
            since = (float(query["since"]) if "since" in query
                     else max((row["created_at"] for row in mine()), default=None))
            c.held.append(query)

            def page():
                newer = [row for row in mine() if since is None or row["created_at"] > since]
                return sorted(newer, key=lambda row: (row["created_at"], row["id"]))[:limit]
            c.arrived.wait_for(lambda: page() or c.test != test, timeout=wait)
            if c.test != test:
                self.close_connection = True
                return None             # its test is over, and so is whoever asked
            found = page()
        return self._send(200, {"messages": list(reversed(found)), "next_cursor": None,
                                "next_since": found[-1]["created_at"] if found else since})

    do_GET = do_POST = do_PUT = do_DELETE = _handle


class FakeControl(BaseHTTPRequestHandler):
    """The control URL of a cloud iPhone session: GET /ops, POST /op."""
    ops = []                  # what GET /ops lists
    calls = []                # every {"op", "kw"} POSTed to /op
    headers_seen = []
    refuse = []               # (status, body): what the next imessage.send ops answer, one each
    drop = 0                  # the next N imessage.send ops are done, and then never answered
    state = "ready"           # what session.state answers

    def log_message(self, *a):
        pass

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        c = FakeControl
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else {}
        if self.headers.get("Authorization") != "Bearer ct_1":
            return self._send(404, {"error": "not found"})
        if self.path == "/ops":
            return self._send(200, {"ops": c.ops})
        if self.path != "/op":
            return self._send(404, {"error": "not found"})
        c.calls.append(body)
        c.headers_seen.append({k.lower(): v for k, v in self.headers.items()})
        if body["op"] == "session.state":
            return self._send(200, {"result": c.state})
        if body["op"] != "imessage.send":
            return self._send(200, {"result": True})
        if c.refuse:
            return self._send(*c.refuse.pop(0))
        message = FakeApi.make(IPHONE, body["kw"])
        if c.drop:
            c.drop -= 1
            self.close_connection = True
            return None
        return self._send(200, {"result": message})

    do_GET = do_POST = _handle


class FakePostHog(BaseHTTPRequestHandler):
    """PostHog's capture endpoint: every event the CLI's detached sender posts."""
    events = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        FakePostHog.events.append(json.loads(self.rfile.read(n)))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


# What each coding agent sets; a test that checks the client must not inherit one.
AGENT_MARKERS = [m.partition("=")[0] for m, _ in telemetry._AGENT_ENV_MARKERS] + ["PH_CLIENT"]


class ImessageCase(unittest.TestCase):
    """A fake API with one iPhone on the account, a fake control URL, a
    throwaway home, and an API key in the environment."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        FakeApi.valid, FakeApi.requests, FakeApi.keys, FakeApi.sessions = {KEY}, [], {}, {}
        FakeApi.phones = {IPHONE: LABEL}
        FakeApi.settings = {IPHONE: status_object(IPHONE)}
        FakeApi.history = {IPHONE: []}
        FakeApi.refuse, FakeApi.fail, FakeApi.drop, FakeApi.outcome = [], None, 0, ("delivered", None)
        FakeApi.live, FakeApi.needs_session, FakeApi.secrets, FakeApi.lose = True, False, 0, 0
        FakeApi.cut, FakeApi.waits, FakeApi.held = 0, False, []
        FakeApi.hook_answer = {"delivered": True, "http_status": 204, "code": None, "duration_ms": 123}
        FakeControl.ops = ["screen.text", "input.tap", "url.open", "imessage.send"]
        FakeControl.calls, FakeControl.headers_seen, FakeControl.refuse = [], [], []
        FakeControl.drop, FakeControl.state = 0, "ready"
        self.api = self.serve(FakeApi)
        FakeApi.control_url = self.serve(FakeControl)
        self.addCleanup(self.end_waits)
        self.env = {**os.environ, "PYTHONPATH": SUPPORT + os.pathsep + SRC,
                    "PHONE_HARNESS_HOME": self.home.name, "PHONE_HARNESS_TELEMETRY": "0",
                    "PHONE_HARNESS_NO_UPDATE_CHECK": "1", "PHONE_HARNESS_CLOUD_API": self.api,
                    "PHONE_HARNESS_CLOUD_OAUTH_ISSUER": self.api, "PHONE_HARNESS_API_KEY": KEY}
        for name in ("PHONE_HARNESS_SESSION", "PHONE_HARNESS_PLATFORM", "ANDROID_SERIAL", "BROWSER", "NO_COLOR"):
            self.env.pop(name, None)
        browser_recorder.recorder.reset()
        # An iMessage call made in this process is noted for its event. That
        # must not outlive the test: the next one may read an event.
        telemetry._imessage.clear()
        self.addCleanup(telemetry._imessage.clear)

    @staticmethod
    def end_waits():
        """A read the fake API still holds gives up: its test is over."""
        with FakeApi.arrived:
            FakeApi.test += 1
            FakeApi.arrived.notify_all()

    def serve(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def run_cli(self, *args, stdin=None, env=None):
        return subprocess.run([sys.executable, "-m", "phone_harness.run", *args], input=stdin,
                              capture_output=True, text=True, env={**self.env, **(env or {})})

    def imessage(self, *args, env=None):
        return self.run_cli("cloud", "imessage", *args, env=env)

    def script(self, code, env=None):
        return self.run_cli(stdin=code, env=env)

    def start(self, phone="ios"):
        """Start a session on the iPhone, as `cloud start` does; scripts then drive it. -> its id."""
        r = self.run_cli("cloud", "start", phone, "--no-watch")
        self.assertEqual(r.returncode, 0, r.stderr)
        return list(FakeApi.sessions)[-1]

    def asked(self, method, suffix):
        return [r for r in FakeApi.requests if r[0] == method and r[1].endswith(suffix)]

    def sends(self):
        return self.asked("POST", "/imessage/messages")

    def ops(self, name="imessage.send"):
        return [call for call in FakeControl.calls if call["op"] == name]

    def hold(self, *rows, device=IPHONE):
        """Put messages in a phone's history, oldest first. A read that waits
        for one is woken."""
        with FakeApi.arrived:
            FakeApi.history[device] += rows
            FakeApi.arrived.notify_all()

    def refuse(self, *answers):
        FakeApi.refuse = list(answers)

    # --- telemetry -------------------------------------------------------------

    def posthog(self):
        """Telemetry on, posting to a fake PostHog."""
        FakePostHog.events = []
        host = self.serve(FakePostHog)
        for name in AGENT_MARKERS + ["DO_NOT_TRACK"]:
            self.env.pop(name, None)
        self.env.update({"PHONE_HARNESS_TELEMETRY": "1", "PH_CLIENT": "test-agent", "PH_POSTHOG_HOST": host})

    def cli_events(self, count, timeout=15.0):
        """The properties of every cli_event, once `count` have arrived. The
        sender is a detached process, so they arrive when they arrive."""
        deadline = time.monotonic() + timeout
        while True:
            got = [e["properties"] for e in FakePostHog.events if e["event"] == "cli_event"]
            if len(got) >= count or time.monotonic() >= deadline:
                self.assertEqual(len(got), count, FakePostHog.events)
                return got
            time.sleep(0.05)

    def cli_event(self, count, **match):
        """The one cli_event with these properties, once `count` have arrived."""
        hits = [e for e in self.cli_events(count) if all(e.get(k) == v for k, v in match.items())]
        self.assertEqual(len(hits), 1, (match, FakePostHog.events))
        return hits[0]

    def assert_no_credential(self, count):
        """`count` cli_events arrived, and nothing sent to PostHog holds the
        account's key or a signing secret. -> the events of the runs that
        made iMessage calls, which is every one but the `cloud start` a test
        begins with."""
        events = [e for e in self.cli_events(count) if e["subcommand"] != "start"]
        blob = json.dumps(FakePostHog.events)
        for credential in CREDENTIALS:
            self.assertNotIn(credential, blob)
        return events


class Send(ImessageCase):
    def test_send_posts_the_recipient_and_the_text_under_a_key_of_its_own_and_answers_at_the_hand_off(self):
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 0, r.stderr)
        [(method, path, headers, body, _query)] = self.sends()
        self.assertEqual(path, f"/me/devices/{IPHONE}/imessage/messages")
        self.assertEqual(body, {"to": NUMBER, "text": SENTENCE})          # no wait of any kind
        self.assertEqual(headers["authorization"], f"Bearer {KEY}")
        self.assertRegex(headers["idempotency-key"], r"^[!-~]{1,128}$")
        [sent] = FakeApi.history[IPHONE]
        self.assertEqual(r.stdout.splitlines(), [
            "sent: the phone handed it to Messages. That is not a failure: its delivery shows in the history "
            "once it is seen, so do not send it again to make sure",
            f"  message      {sent['id']}",
            f"  characters   {len(SENTENCE)}",
            f"  check        phone-harness cloud imessage list {IPHONE} --outbound"])
        self.assertNotIn(MARK, r.stdout)
        for word in (NUMBER, SENTENCE):                    # what was typed is not said back
            self.assertNotIn(word, r.stdout + r.stderr)
        # The delivery is reported after: the list shows the message delivered.
        listed = self.imessage("list", IPHONE, "--outbound", "--json")
        self.assertEqual([(m["id"], m["status"]) for m in json.loads(listed.stdout)], [(sent["id"], "delivered")])

        again = self.imessage("send", "ios", EMAIL, SENTENCE, "--wait-for-delivery")
        self.assertEqual(again.returncode, 0, again.stderr)
        first, second = self.sends()
        self.assertEqual(second[3], {"to": EMAIL, "text": SENTENCE, "wait": "delivered"})
        self.assertNotEqual(first[2]["idempotency-key"], second[2]["idempotency-key"])     # one for each command
        self.assertEqual(again.stdout.splitlines()[0],
                         f"{MARK} delivered: Messages showed Delivered, or a read receipt, under it")
        self.assertNotIn("check", again.stdout)

    def test_the_wait_in_seconds_is_gone_and_waiting_for_the_delivery_takes_no_value(self):
        for args in (["--wait", "8"], ["--wait=2.5"], ["--wait"]):
            r = self.imessage("send", IPHONE, NUMBER, SENTENCE, *args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("unrecognized arguments: --wait", r.stderr)
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--wait-for-delivery=yes")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.sends(), [])

    def test_a_send_gives_the_api_long_enough_for_the_longest_wait(self):
        asked = []

        def api(method, path, body=None, **kw):
            asked.append((path, body, kw["timeout"]))
            return {"id": "msg_1", "status": "sent"}
        with mock.patch.object(cloud, "_api", api):
            imessage.send(IPHONE, NUMBER, SENTENCE)
            imessage.send(IPHONE, NUMBER, SENTENCE, wait_for_delivery=True)
        self.assertEqual([(body, timeout) for _path, body, timeout in asked], [
            ({"to": NUMBER, "text": SENTENCE}, 30 + imessage.ANSWER_MARGIN),
            ({"to": NUMBER, "text": SENTENCE, "wait": "delivered"}, 30 + imessage.ANSWER_MARGIN)])

    def test_only_delivered_is_reported_as_delivered(self):
        # Each is how a send that waited for its delivery ended.
        hint = f"`phone-harness cloud imessage list {IPHONE} --outbound` shows what the phone sent"
        for status, reason, code, says in (
                ("delivered", None, 0, "delivered: Messages showed Delivered"),
                ("sent", None, 0, "sent: the phone handed it to Messages, and its delivery was not seen "
                                  "within the wait. That is not a failure, and it may well have been "
                                  "delivered: do not send it again to make sure"),
                ("queued", None, 0, "queued: still going; the phone has been asked and has not picked the "
                                    "message up yet"),
                ("sending", None, 0, "sending: still going; the phone has picked the message up and has not "
                                     "finished"),
                ("failed", "not_imessage", 1, "failed: Messages said Not Delivered and the conversation is a "
                                              "text-message one, so the recipient is not on iMessage "
                                              "(not_imessage)."),
                ("failed", "not_delivered", 1, "failed: Messages said Not Delivered (not_delivered)."),
                ("failed", "phone_did_not_respond", 1, "failed: the phone never picked the message up (asleep "
                                                       "past waking, offline, or without the shortcut Phone "
                                                       "Harness puts on it), so nothing was sent "
                                                       "(phone_did_not_respond)."),
                ("failed", "shortcut_failed", 1, "failed: the phone's host could not start the shortcut, so "
                                                 "nothing was sent (shortcut_failed)."),
                ("failed", "phone_needs_update", 1, "failed: the phone's host software is too old"),
                ("failed", "unreadable", 1, "failed: Phone Harness could not read the message back to hand it "
                                            "to the phone, so nothing was sent (unreadable)."),
                ("failed", "a_reason_from_later", 1, "failed: it did not go (a_reason_from_later)."),
                ("failed", None, 1, "failed: it did not go."),
                ("unknown", None, 1, "unknown: the phone took the message and nothing more could be "
                                     "confirmed; do not send it again blindly."),
                ("a_status_from_later", None, 1, "a_status_from_later: not a status this version knows, "
                                                 "so not a delivery.")):
            with self.subTest(status=status, reason=reason):
                FakeApi.outcome = (status, reason)
                r = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--wait-for-delivery")
                self.assertEqual(self.sends()[-1][3]["wait"], "delivered")
                self.assertEqual(r.returncode, code, r.stderr)
                self.assertIn(says, r.stdout if code == 0 else r.stderr)
                self.assertEqual(MARK in r.stdout, status == "delivered")
                made = FakeApi.history[IPHONE][-1]["id"]
                self.assertIn(made, r.stdout if code == 0 else r.stderr)
                if code:
                    self.assertEqual(r.stdout, "")
                    # Where to look is said for a send that may have gone, not for one that did not.
                    self.assertEqual(hint in r.stderr, status != "failed")
                if status in ("sent", "queued", "sending"):
                    self.assertIn(f"phone-harness cloud imessage list {IPHONE} --outbound", r.stdout)

    def test_sent_is_a_success_that_is_not_called_delivered_and_is_never_sent_again(self):
        FakeApi.outcome = ("sent", None)
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("That is not a failure: its delivery shows in the history once it is seen, so do not send "
                      "it again to make sure", r.stdout)
        self.assertNotIn(MARK, r.stdout)
        self.assertEqual(len(self.sends()), 1)

    def test_a_phone_that_stopped_to_ask_a_question_gets_its_own_help(self):
        FakeApi.outcome = ("failed", "setup_incomplete")
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("failed: the phone stopped to ask a question before it took the message, so nothing was "
                      "sent and nothing will be (setup_incomplete). Answer it on the phone's screen (Allow, or "
                      "Always Allow), then send again; `phone-harness cloud open` puts the phone in front of "
                      "a person.", r.stderr)

    def test_json_prints_the_message_and_keeps_the_exit_code(self):
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {**FakeApi.history[IPHONE][0], "status": "sent", "delivered_at": None})
        FakeApi.outcome = ("failed", "not_imessage")
        failed = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--json")
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["status"], "failed")
        self.assertIn("so the recipient is not on iMessage (not_imessage).", failed.stderr)

    def test_a_text_that_starts_with_a_dash_goes_after_two_dashes(self):
        text = "- milk\n- eggs"
        r = self.imessage("send", IPHONE, NUMBER, "--wait-for-delivery", "--", text)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sends()[0][3], {"to": NUMBER, "text": text, "wait": "delivered"})
        after = self.imessage("send", "--", IPHONE, NUMBER, "--wait-for-delivery")       # nothing after it is a flag
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(self.sends()[1][3], {"to": NUMBER, "text": "--wait-for-delivery"})
        bare = self.imessage("send", IPHONE, NUMBER, "-5 degrees here")
        self.assertEqual(bare.returncode, 2)
        self.assertIn("unrecognized arguments", bare.stderr)
        self.assertEqual(len(self.sends()), 2)

    def test_a_command_with_a_word_missing_or_a_flag_of_another_verb_sends_nothing(self):
        for args in (["send"], ["send", IPHONE], ["send", IPHONE, NUMBER], ["send", NUMBER, SENTENCE],
                     ["send", IPHONE, NUMBER, SENTENCE, "and more"],
                     ["send", IPHONE, NUMBER, SENTENCE, "--inbound"],
                     ["send", IPHONE, NUMBER, SENTENCE, "--url", WEBHOOK],
                     ["send", IPHONE, NUMBER, SENTENCE, "--follow"],
                     ["text", IPHONE, NUMBER, SENTENCE], [IPHONE, NUMBER, SENTENCE], []):
            r = self.imessage(*args)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn("Usage: phone-harness cloud imessage request [DEVICE]", r.stderr)
            self.assertIn("phone-harness cloud imessage send DEVICE TO TEXT [--wait-for-delivery]", r.stderr)
            self.assertEqual(r.stdout, "")
            for word in (NUMBER, SENTENCE, WEBHOOK):
                self.assertNotIn(word, r.stderr)
        self.assertEqual(FakeApi.requests, [])             # not even the account was asked

    def test_a_text_that_is_empty_or_too_long_is_refused_here(self):
        long = self.imessage("send", IPHONE, NUMBER, "x" * 4001)
        self.assertEqual(long.returncode, 1)
        self.assertEqual(long.stderr.strip(), "the text is 4,001 characters; the most is 4,000")
        empty = self.imessage("send", IPHONE, NUMBER, "")
        self.assertEqual(empty.returncode, 1)
        self.assertEqual(empty.stderr.strip(), "the text must be 1 to 4,000 characters of plain text")
        nobody = self.imessage("send", IPHONE, " ", SENTENCE)
        self.assertEqual(nobody.returncode, 1)
        self.assertIn("the recipient must be one phone number (+14155550123) or one email address", nobody.stderr)
        self.assertNotIn(SENTENCE, nobody.stderr)
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.imessage("send", IPHONE, NUMBER, "x" * 4000).returncode, 0)

    def test_a_refusal_says_what_the_api_said_and_what_to_do_and_never_the_waitlist(self):
        status = f"`phone-harness cloud imessage status {IPHONE}`"
        for answer, says in (
                ((403, {"error": "iMessage is not switched on for this iPhone", "code": "imessage_not_enabled"}),
                 "iMessage is not switched on for this iPhone. Nothing was sent. `phone-harness cloud imessage "
                 f"request {IPHONE}` asks Phone Harness to switch it on, free."),
                ((409, {"error": "This iPhone is not set up for iMessage yet.", "code": "imessage_needs_setup"}),
                 "This iPhone is not set up for iMessage yet. Nothing was sent. Run `phone-harness cloud "
                 f"imessage setup {IPHONE}` once, then send again."),
                ((409, {"error": "Sending is paused on this iPhone", "code": "imessage_paused"}),
                 "Sending is paused on this iPhone. Nothing was sent. Sending stays off until the pause is "
                 f"lifted, so do not keep trying. {status} says who paused it."),
                ((409, {"error": "The phone is busy with another operation", "retry_after_seconds": 1}),
                 "The phone is busy with another operation. Nothing was sent. Try again in 1s."),
                ((409, {"error": "That Idempotency-Key was used with a different message",
                        "code": "idempotency_conflict"}),
                 "That Idempotency-Key was used with a different message. Nothing was sent."),
                ((429, {"error": "Too many messages to one recipient", "code": "rate_limited",
                        "limit": "sends_per_recipient_per_minute", "retry_after_seconds": 42},
                  {"Retry-After": "42"}),
                 "Too many messages to one recipient. Nothing was sent. That is the cap on sends a minute "
                 f"to one recipient. Try again in 42s. {status} shows the caps and the use."),
                ((429, {"error": "This iPhone has sent its messages for today", "code": "rate_limited",
                        "limit": "sends_per_day", "retry_after_seconds": 7200}),
                 "Nothing was sent. That is the cap on sends a day from this phone. Try again in 2 hours."),
                ((429, {"error": "Too many new contacts", "code": "rate_limited",
                        "limit": "new_contacts_per_hour", "retry_after_seconds": 600}),
                 "That is the cap on new contacts an hour. Try again in 10 min."),
                ((503, {"error": "iMessage is closed right now", "code": "imessage_unavailable"}),
                 "iMessage is closed right now. Nothing was sent."),
                ((400, {"error": "That is not a phone number or an email address", "code": "bad_recipient"}),
                 "That is not a phone number or an email address. Nothing was sent."),
                ((404, {"error": "No such assigned iPhone"}),
                 "No such assigned iPhone. Nothing was sent. `phone-harness cloud ls` lists this account's "
                 "phones."),
                ((404, {"error": "No such assigned iPhone", "code": "not_found"}),      # with a code or without
                 "No such assigned iPhone. Nothing was sent. `phone-harness cloud ls` lists"),
                ((500, {"error": "Internal error"}),
                 "Internal error (HTTP 500). It is not known whether the message went. Do not send it again "
                 f"blindly: `phone-harness cloud imessage list {IPHONE} --outbound` shows what the phone sent")):
            with self.subTest(answer=answer[1]):
                before = len(self.sends())
                self.refuse(answer)
                r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(says, r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertNotIn("isn't enabled for phones", r.stderr)
                self.assertNotIn("source=cli", r.stderr)
                self.assertEqual(len(self.sends()), before + 1)        # and a cap is never tried again
        self.assertEqual(FakeApi.history[IPHONE], [])

    def test_a_busy_service_is_waited_out_and_asked_once_more(self):
        self.refuse(BUSY)
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 0, r.stderr)
        first, second = self.sends()
        self.assertEqual((first[3], first[2]["idempotency-key"]), (second[3], second[2]["idempotency-key"]))
        self.assertEqual(len(FakeApi.history[IPHONE]), 1)

        self.refuse(BUSY, BUSY)                             # once more, and no more than once
        still = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(still.returncode, 1)
        self.assertIn("Too many messages are being sent right now. Nothing was sent. Try again in 1s.",
                      still.stderr)
        self.assertEqual(len(self.sends()), 4)
        self.assertEqual(len(FakeApi.history[IPHONE]), 1)

    def test_the_wait_a_busy_service_names_is_the_wait_and_a_long_one_is_the_callers(self):
        answers = []

        def api(method, path, body=None, **kw):
            answers.append(path)
            raise cloud.CloudError(503, {"error": "Too many messages are being sent right now",
                                         "code": "imessage_busy", "retry_after_seconds": pause},
                                   {"Retry-After": str(pause)})
        for pause, slept in ((2, [2]), (10, [10]), (11, []), (600, [])):
            answers.clear()
            with mock.patch.object(cloud, "_api", api), mock.patch.object(imessage.time, "sleep") as sleep:
                with self.assertRaises(imessage.ImessageError) as caught:
                    imessage.send(IPHONE, NUMBER, SENTENCE)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], slept)
            self.assertEqual(len(answers), 1 + len(slept))
            self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.retry_after),
                             ("imessage_busy", 503, pause))

    def test_an_api_from_before_imessage_and_a_signed_out_machine_say_so(self):
        FakeApi.live = False
        old = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(old.returncode, 1)
        self.assertEqual(old.stderr.strip(),
                         f"{self.api} has no iMessage yet, so nothing was sent, read or changed.")
        FakeApi.live = True
        out = self.imessage("send", IPHONE, NUMBER, SENTENCE, env={"PHONE_HARNESS_API_KEY": "pck_wrong"})
        self.assertEqual(out.returncode, 1)
        self.assertIn("phone-harness cloud login", out.stderr)
        down = self.imessage("status", IPHONE, env={"PHONE_HARNESS_CLOUD_API": "http://127.0.0.1:1"})
        self.assertEqual(down.returncode, 1)
        self.assertIn("Could not reach http://127.0.0.1:1", down.stderr)

    def test_an_answer_that_is_lost_is_asked_for_again_under_the_same_key(self):
        FakeApi.drop = 1
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 0, r.stderr)
        first, second = self.sends()
        self.assertEqual(first[2]["idempotency-key"], second[2]["idempotency-key"])
        self.assertEqual(first[3], second[3])
        [sent] = FakeApi.history[IPHONE]                    # one message, not two
        self.assertIn(sent["id"], r.stdout)

    def test_a_repeat_that_finds_the_first_request_still_going_says_so_and_is_no_failure(self):
        # The first answer never came. The same key again is answered with the message as it stands.
        for standing in ("queued", "sending"):
            FakeApi.requests, FakeApi.drop, FakeApi.outcome = [], 1, (standing, None)
            r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
            self.assertEqual((r.returncode, r.stderr), (0, ""), standing)
            first, second = self.sends()
            self.assertEqual(first[2]["idempotency-key"], second[2]["idempotency-key"])
            self.assertIn(f"{standing}: still going; the phone has ", r.stdout)
            self.assertIn(f"phone-harness cloud imessage list {IPHONE} --outbound", r.stdout)
            self.assertNotIn(MARK, r.stdout)
        self.assertEqual(len(FakeApi.history[IPHONE]), 2)                   # one message for each command

    def test_two_lost_answers_leave_the_send_unconfirmed_and_it_is_not_tried_again(self):
        FakeApi.drop = 2
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"Could not reach {self.api}", r.stderr)
        self.assertIn("so it is not known whether the message went. Do not send it again blindly: "
                      f"`phone-harness cloud imessage list {IPHONE} --outbound` shows what the phone sent",
                      r.stderr)
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual(len(FakeApi.history[IPHONE]), 1)

    def test_a_refusal_that_follows_a_lost_answer_does_not_say_that_nothing_was_sent(self):
        # The refusal is of the second request. Nothing says what became of the first: a repeat is
        # looked up before anything is checked, but no refusal says that the service could look.
        for refusal, word in (((429, {"error": "Too many messages to one recipient", "code": "rate_limited",
                                      "limit": "sends_per_recipient_per_minute", "retry_after_seconds": 30}),
                               "rate_limited"),
                              ((503, {"error": "iMessage is closed on the service",
                                      "code": "imessage_unavailable"}), "imessage_unavailable"),
                              ((409, {"error": "The phone is busy with another operation",
                                      "retry_after_seconds": 1}), "HTTP 409"),
                              ((409, NO_SESSION), "no_session")):
            FakeApi.requests, FakeApi.lose = [], 1
            self.refuse(refusal)
            r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
            self.assertEqual(r.returncode, 1, word)
            self.assertIn(f"An answer to this send was lost, and asking again was refused ({word}), so it is "
                          "not known whether the message went. Do not send it again blindly: "
                          f"`phone-harness cloud imessage list {IPHONE} --outbound` shows what the phone sent",
                          r.stderr)
            self.assertNotIn("Nothing was sent", r.stderr)
            first, second = self.sends()                    # and no session is started to try a third time
            self.assertEqual(first[2]["idempotency-key"], second[2]["idempotency-key"])
            self.assertEqual(self.asked("POST", "/sessions"), [])

    def test_an_answer_that_is_not_a_message_is_unconfirmed_too(self):
        with mock.patch.object(cloud, "_api", lambda *a, **kw: {"ok": True}):
            with self.assertRaises(imessage.ImessageError) as caught:
                imessage.send(IPHONE, NUMBER, SENTENCE)
        self.assertEqual(caught.exception.code, "unconfirmed")
        self.assertIn("The answer to this send was not a message, so it is not known whether the message went",
                      str(caught.exception))


class NoSession(ImessageCase):
    def test_a_send_with_no_session_starts_one_waits_sends_once_more_and_leaves_it_running(self):
        FakeApi.needs_session = True
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 0, r.stderr)
        [created] = self.asked("POST", "/sessions")
        self.assertEqual(created[3], {"timeout_seconds": 900, "platform": "ios", "kind": "device",
                                      "device_id": IPHONE})
        self.assertRegex(created[2]["idempotency-key"], r"^[0-9a-f]{32}$")
        first, second = self.sends()
        self.assertEqual(first[3], second[3])
        self.assertEqual(first[2]["idempotency-key"], second[2]["idempotency-key"])
        self.assertNotEqual(first[2]["idempotency-key"], created[2]["idempotency-key"])
        [sid] = FakeApi.sessions                            # nothing stopped it
        self.assertIn(f"This iPhone had no running session, so one was started and left running: {sid}, "
                      "expires in 15 min.", r.stdout)
        self.assertIn(f"`phone-harness cloud stop {sid}` ends it.", r.stdout)
        self.assertIn("sent: the phone handed it to Messages", r.stdout)
        self.assertEqual(len(FakeApi.history[IPHONE]), 1)
        # Nothing was attached, so it is what scripts on this machine drive now, and it is said.
        self.assertIn("Scripts on this machine now drive it.", r.stdout)
        self.assertIn(sid, self.run_cli("cloud").stdout)

        again = self.imessage("send", IPHONE, NUMBER, SENTENCE)        # and the next one just sends
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn("started", again.stdout)
        self.assertEqual(len(self.asked("POST", "/sessions")), 1)

    def test_the_session_it_starts_does_not_move_the_phone_scripts_already_drive(self):
        FakeApi.phones[SECOND] = "Back office"
        FakeApi.settings[SECOND], FakeApi.history[SECOND] = status_object(SECOND), []
        mine = self.start(IPHONE)
        FakeApi.needs_session = True
        r = self.imessage("send", SECOND, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 0, r.stderr)
        other = [sid for sid in FakeApi.sessions if sid != mine][0]
        self.assertIn(f"`--session {other}` targets it.", r.stdout)
        self.assertNotIn("now drive it", r.stdout)
        self.assertIn(mine, self.run_cli("cloud").stdout)              # still the attached one
        self.assertEqual(len(FakeApi.history[SECOND]), 1)

    def test_json_keeps_stdout_for_the_message_and_says_the_rest_on_stderr(self):
        FakeApi.needs_session = True
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {**FakeApi.history[IPHONE][0], "status": "sent", "delivered_at": None})
        self.assertIn("one was started and left running", r.stderr)

    def test_it_is_tried_once_more_and_no_more(self):
        self.refuse((409, NO_SESSION), (409, NO_SESSION))
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Start a session on this iPhone first. Nothing was sent.", r.stderr)
        self.assertIn("one was started and left running", r.stdout)
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual(len(FakeApi.sessions), 1)
        self.assertEqual(FakeApi.history[IPHONE], [])

    def test_a_session_that_cannot_start_is_explained_as_a_start_is(self):
        FakeApi.needs_session = True
        real = FakeApi._session

        def refused(handler, method, parts, body):
            if method == "POST":
                return handler._send(409, {"error": "That phone is not on its host", "code": "device_unavailable"})
            return real(handler, method, parts, body)
        with mock.patch.object(FakeApi, "_session", refused):
            r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("That phone is granted to this account but not on its host right now.", r.stderr)
        self.assertEqual(len(self.sends()), 1)


# What `cloud imessage setup` says before it starts, which is while it can be of use.
SETTING_UP = [f"Setting up iMessage on your iPhone, {LABEL}: about five seconds, and up to half a minute when "
              "the phone does not answer.",
              "If the phone's screen asks a question, choose Allow or Always Allow; setup waits for the answer."]


class Setup(ImessageCase):
    def test_setup_posts_nothing_but_the_request_and_prints_the_state(self):
        FakeApi.settings[IPHONE].update(state="needs_setup", detail="Run setup once to pair this iPhone.")
        FakeApi.settings[IPHONE]["setup"]["paired"] = False
        r = self.imessage("setup", "ios")
        self.assertEqual(r.returncode, 0, r.stderr)
        [(method, path, headers, body, _query)] = self.asked("POST", "/imessage/setup")
        self.assertEqual(path, f"/me/devices/{IPHONE}/imessage/setup")
        self.assertIsNone(body)
        self.assertEqual(headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(r.stdout.splitlines()[:3],
                         SETTING_UP + [f"{MARK} iMessage on your iPhone, {LABEL} ({IPHONE}): ready"])
        self.assertIn("the phone is on its Home Screen", r.stdout)
        as_json = self.imessage("setup", IPHONE, "--json")
        self.assertEqual(json.loads(as_json.stdout)["state"], "ready")     # stdout is the answer alone
        self.assertEqual(as_json.stderr.splitlines(), SETTING_UP)

    def test_setup_allows_the_phone_the_time_it_can_take(self):
        seen = {}

        def api(method, path, body=None, **kw):
            seen.update(method=method, path=path, body=body, **kw)
            return status_object(IPHONE)
        with mock.patch.object(cloud, "_api", api):
            self.assertEqual(imessage.setup(IPHONE)["state"], "ready")
        self.assertEqual((seen["method"], seen["path"], seen["body"]),
                         ("POST", f"/me/devices/{IPHONE}/imessage/setup", None))
        # About five seconds, and about half a minute when the phone does not
        # answer or nobody answers what its screen asks.
        self.assertGreaterEqual(seen["timeout"], 60)

    def test_a_phone_that_did_not_finish_is_told_in_the_apis_own_words(self):
        # The API says which it was, and its sentence is printed as it is: nothing is added to it.
        for said in ("This iPhone asked a question and nobody answered it. Answer it on the phone's screen "
                     "(Allow, or Always Allow), then run setup again.",
                     "The Phone Harness shortcuts are not on this iPhone yet. Phone Harness puts them there: "
                     "write to support."):
            self.refuse((409, {"error": said, "code": "imessage_needs_setup"}))
            r = self.imessage("setup", IPHONE)
            self.assertEqual(r.returncode, 1)
            self.assertEqual(r.stderr.strip(), said)
            self.assertEqual(r.stdout.splitlines(), SETTING_UP)

    def test_a_state_that_is_not_ready_is_printed_with_what_to_do(self):
        def api(method, path, body=None, **kw):
            if path == "/me":
                return {"uid": "u1", "available": [{"platform": "ios", "kind": "device", "id": IPHONE,
                                                    "label": LABEL}]}
            return status_object(IPHONE, state="paused", detail="Sending is paused after five failed sends.")
        out = io.StringIO()
        with mock.patch.object(cloud, "_api", api), contextlib.redirect_stdout(out):
            self.assertEqual(cloud.cli(["imessage", "setup", IPHONE]), 0)
        self.assertEqual(out.getvalue().splitlines(), SETTING_UP + [
            f"iMessage on your iPhone, {LABEL} ({IPHONE}): paused",
            "               Sending is paused after five failed sends."])

    def test_other_refusals_of_a_setup_exit_non_zero_and_say_what_to_do(self):
        for answer, says in (
                ((403, {"error": "iMessage is not switched on for this iPhone", "code": "imessage_not_enabled"}),
                 f"iMessage is not switched on for this iPhone. `phone-harness cloud imessage request {IPHONE}` "
                 "asks Phone Harness to switch it on, free."),
                ((409, {"error": "The phone is busy with another operation", "retry_after_seconds": 1}),
                 "The phone is busy with another operation. Try again in 1s."),
                ((503, {"error": "iMessage is closed right now", "code": "imessage_unavailable"}),
                 "iMessage is closed right now."),
                ((502, {"error": "Bad gateway"}), "Bad gateway (HTTP 502).")):
            self.refuse(answer)
            r = self.imessage("setup", IPHONE)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn(says, r.stderr)
            self.assertNotIn("Nothing was sent", r.stderr)             # it was not a send
            self.assertNotIn("isn't enabled for phones", r.stderr)
        FakeApi.live = False
        self.assertIn("has no iMessage yet", self.imessage("setup", IPHONE).stderr)

    def test_setup_with_no_session_starts_one_first_as_a_send_does(self):
        FakeApi.needs_session = True
        r = self.imessage("setup", IPHONE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.asked("POST", "/imessage/setup")), 2)
        [sid] = FakeApi.sessions
        self.assertIn(f"This iPhone had no running session, so one was started and left running: {sid}",
                      r.stdout)
        self.assertIn(f"iMessage on your iPhone, {LABEL} ({IPHONE}): ready", r.stdout)

    def test_a_send_never_runs_setup_itself(self):
        self.refuse((409, {"error": "This iPhone is not set up for iMessage yet", "code": "imessage_needs_setup"}))
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"Run `phone-harness cloud imessage setup {IPHONE}` once, then send again.", r.stderr)
        self.assertEqual(self.asked("POST", "/imessage/setup"), [])
        self.assertEqual(len(self.sends()), 1)


class WhichPhone(ImessageCase):
    def test_the_phone_is_named_by_id_by_label_or_as_ios_when_there_is_one(self):
        for named in (IPHONE, IPHONE.upper(), LABEL, LABEL.lower(), "ios"):
            r = self.imessage("send", named, NUMBER, SENTENCE)
            self.assertEqual(r.returncode, 0, (named, r.stderr))
        self.assertEqual({req[1] for req in self.sends()}, {f"/me/devices/{IPHONE}/imessage/messages"})

    def test_a_name_that_is_no_iphone_of_the_account_is_not_said_back_and_nothing_is_sent(self):
        for named in (NUMBER, "prof-1", "Saved phone", "android", "iph-ffffffffff"):
            r = self.imessage("send", named, NUMBER, SENTENCE)
            self.assertEqual(r.returncode, 1, named)
            self.assertIn("No iPhone in this account's catalog has that id or label.", r.stderr)
            self.assertIn(IPHONE, r.stderr)                 # the ones it does have
            for word in (NUMBER, SENTENCE, "Saved phone"):
                self.assertNotIn(word, r.stderr)
        self.assertEqual(self.sends(), [])

    def test_ios_with_two_iphones_asks_which_and_sends_nothing(self):
        FakeApi.phones[SECOND] = "Back office"
        FakeApi.settings[SECOND], FakeApi.history[SECOND] = status_object(SECOND), []
        r = self.imessage("send", "ios", NUMBER, SENTENCE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("That names 2 iPhones. Pass a catalog id.", r.stderr)
        self.assertIn(IPHONE, r.stderr)
        self.assertIn(SECOND, r.stderr)
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.imessage("send", "back office", NUMBER, SENTENCE).returncode, 0)
        self.assertEqual(self.sends()[0][1], f"/me/devices/{SECOND}/imessage/messages")

    def test_an_account_with_no_iphone_is_told_how_to_get_one(self):
        FakeApi.phones = {}
        r = self.imessage("status", "ios")
        self.assertEqual(r.returncode, 1)
        self.assertIn("This account's catalog has no iPhone. `phone-harness cloud reserve` asks for one.",
                      r.stderr)


class Read(ImessageCase):
    def history(self):
        # Each age sits in the middle of the minute it is printed as.
        self.hold(outbound(1, IPHONE, NUMBER, SENTENCE, age=390),
                  inbound(2, IPHONE, REPLY_FROM, REPLY, age=330),
                  inbound(3, IPHONE, "Pat Example", "line one\nline two", age=210),
                  outbound(4, IPHONE, EMAIL, "Did not go", "failed", "not_imessage", age=90),
                  inbound(5, IPHONE, EMAIL, "Note to self", own=True, age=20))

    def test_list_prints_the_messages_newest_first_one_to_a_line(self):
        self.history()
        r = self.imessage("list", "ios")
        self.assertEqual(r.returncode, 0, r.stderr)
        [(method, path, _headers, _body, query)] = self.asked("GET", "/imessage/messages")
        self.assertEqual((path, query), (f"/me/devices/{IPHONE}/imessage/messages", {"limit": "20"}))
        self.assertEqual(r.stdout.splitlines()[0].split(), ["WHEN", "DIRECTION", "WITH", "STATUS", "TEXT"])
        lines = r.stdout.splitlines()[1:]
        self.assertEqual(len(lines), 5)
        self.assertRegex(lines[0], rf"^just now +inbound \(own\) +{EMAIL} +received +Note to self$")
        self.assertRegex(lines[1], rf"^1 min ago +outbound +{EMAIL} +failed \(not_imessage\) +Did not go$")
        self.assertRegex(lines[2], r"^3 min ago +inbound +Pat Example +received +line one line two$")
        self.assertRegex(lines[3], rf"^5 min ago +inbound +\{REPLY_FROM} +received +{REPLY}$")
        self.assertRegex(lines[4], rf"^6 min ago +outbound +\{NUMBER} +delivered +{SENTENCE}$")

    def test_json_is_the_messages_as_the_api_gave_them(self):
        self.history()
        r = self.imessage("list", IPHONE, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), list(reversed(FakeApi.history[IPHONE])))
        self.assertEqual(json.loads(r.stdout)[2]["text"], "line one\nline two")    # exactly, line break and all

    def test_the_flags_become_the_query(self):
        self.history()
        for args, query in ((["--inbound"], {"limit": "20", "direction": "inbound"}),
                            (["--outbound", "--limit", "2"], {"limit": "2", "direction": "outbound"}),
                            (["--since=1765200000", "--limit=7"], {"limit": "7", "since": "1765200000.0"}),
                            (["--since", "1765200000.25"], {"limit": "20", "since": "1765200000.25"})):
            r = self.imessage("list", IPHONE, *args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.asked("GET", "/imessage/messages")[-1][4], query)
        inbound_only = self.imessage("list", IPHONE, "--inbound", "--json")
        self.assertEqual([m["direction"] for m in json.loads(inbound_only.stdout)], ["inbound"] * 3)
        before = len(self.asked("GET", "/imessage/messages"))
        for args, says in ((["--inbound", "--outbound"], "Usage: phone-harness cloud imessage"),
                           (["--limit", "0"], "--limit must be a whole number, 1 or more."),
                           (["--limit", "many"], "--limit must be a whole number, 1 or more."),
                           (["--since", "yesterday"], "--since must be Unix seconds, a number."),
                           (["--since", "nan"], "since must be Unix seconds, a number"),
                           (["--wait-for-delivery"], "Usage: phone-harness cloud imessage")):
            r = self.imessage("list", IPHONE, *args)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn(says, r.stderr)
        self.assertEqual(len(self.asked("GET", "/imessage/messages")), before)

    def test_more_than_a_page_is_read_a_page_at_a_time(self):
        self.hold(*(inbound(n, IPHONE, REPLY_FROM, f"message {n}", age=1000 - n) for n in range(1, 151)))
        r = self.imessage("list", IPHONE, "--limit", "120", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual([m["text"] for m in got], [f"message {n}" for n in range(150, 30, -1)])
        self.assertEqual([req[4] for req in self.asked("GET", "/imessage/messages")],
                         [{"limit": "100"}, {"limit": "20", "cursor": "100"}])
        everything = self.imessage("list", IPHONE, "--limit", "500", "--json")
        self.assertEqual(len(json.loads(everything.stdout)), 150)              # and it stops at the end

    def test_what_was_erased_or_cut_short_or_was_only_spaces_says_so(self):
        gone = {**inbound(1, IPHONE, None, "x", age=90), "text": None, "from": None, "erased": True}
        long = {**inbound(2, IPHONE, REPLY_FROM, "A very long letter", age=60), "truncated": True,
                "characters": 20000}
        blank = inbound(3, IPHONE, REPLY_FROM, " \n ", age=30)      # a space is enough for one to arrive
        self.hold(gone, long, blank)
        lines = self.imessage("list", IPHONE).stdout.splitlines()[1:]
        self.assertRegex(lines[0], rf"inbound +\{REPLY_FROM} +received +\(no text\)$")
        self.assertRegex(lines[1], r"received +A very long letter \(cut short: 20,000 characters\)$")
        self.assertRegex(lines[2], r"inbound +- +received +\(erased\)$")

    def test_an_empty_history_says_so(self):
        r = self.imessage("list", IPHONE)
        self.assertEqual((r.returncode, r.stdout.strip()),
                         (0, f"No messages. `phone-harness cloud imessage status {IPHONE}` says whether "
                             "iMessage is on for this phone."))
        self.assertEqual(json.loads(self.imessage("list", IPHONE, "--json").stdout), [])
        # A read that was narrowed found nothing, which says nothing about the phone.
        for narrowed in (["--inbound"], ["--since", "1765200000"]):
            self.assertEqual(self.imessage("list", IPHONE, *narrowed).stdout.strip(), "No messages.")


class Status(ImessageCase):
    def test_status_prints_the_state_the_caps_and_the_use(self):
        r = self.imessage("status", LABEL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.asked("GET", "/imessage")[0][1], f"/me/devices/{IPHONE}/imessage")
        self.assertEqual(r.stdout.splitlines(), [
            f"{MARK} iMessage on your iPhone, {LABEL} ({IPHONE}): ready",
            "  setup        paired 1 day ago",
            "  sends        3 of 1,000 in the last 24 hours; at most 30 a minute to one recipient",
            "  new contacts 1 of 25 in the last 24 hours, 0 of 10 in the last hour",
            "  webhook      none: inbound messages are kept in the history and POSTed nowhere",
            "  last sent    3 min ago",
            "  last inbound 1 min ago",
            "  history      kept 30 days"])
        self.assertNotIn("address", r.stdout)

    def test_a_phone_that_is_not_ready_says_why_and_still_exits_zero(self):
        FakeApi.settings[IPHONE].update(state="paused", detail="Sending is paused after five failed sends.",
                                        paused={"at": time.time() - 7300, "reason": "failures"})
        r = self.imessage("status", IPHONE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[:3], [
            f"iMessage on your iPhone, {LABEL} ({IPHONE}): paused",
            "               Sending is paused after five failed sends.",
            "  paused       2 hours ago after failed sends"])
        FakeApi.settings[IPHONE]["paused"]["reason"] = "operator"
        self.assertIn("  paused       2 hours ago by Phone Harness", self.imessage("status", IPHONE).stdout)
        FakeApi.settings[IPHONE] = status_object(IPHONE, state="needs_setup", detail="Run setup once.")
        FakeApi.settings[IPHONE]["setup"].update(paired=False, paired_at=None, last_sent_at=None,
                                                 last_inbound_at=None)
        unpaired = self.imessage("status", IPHONE).stdout
        self.assertIn(f"({IPHONE}): needs_setup", unpaired)
        self.assertIn("  setup        not run yet", unpaired)
        self.assertIn("  last sent    never", unpaired)
        self.assertNotIn(MARK, unpaired)

    def test_json_is_the_status_object(self):
        r = self.imessage("status", IPHONE, "--json")
        self.assertEqual(json.loads(r.stdout), json.loads(json.dumps(FakeApi.settings[IPHONE])))
        self.assertEqual(self.imessage("status", IPHONE, "--url", WEBHOOK).returncode, 1)
        self.assertEqual(self.asked("PUT", "/imessage"), [])


class SwitchedOff(ImessageCase):
    """Phone Harness has not switched iMessage on for the phone. Only a send
    and a setup are refused: its status and its history answer, as what they are."""

    def setUp(self):
        super().setUp()
        FakeApi.settings[IPHONE] = switched_off(IPHONE)

    def test_status_says_so_as_the_state_and_is_not_an_error(self):
        r = self.imessage("status", IPHONE)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.splitlines()[:4], [
            f"iMessage on your iPhone, {LABEL} ({IPHONE}): not_enabled",
            "               iMessage is not switched on for this phone.",
            "  setup        not run yet",
            "  sends        0 of 1,000 in the last 24 hours; at most 30 a minute to one recipient"])
        self.assertNotIn(MARK, r.stdout)
        as_json = self.imessage("status", IPHONE, "--json")
        self.assertEqual((as_json.returncode, as_json.stderr), (0, ""))
        self.assertEqual((json.loads(as_json.stdout)["state"], json.loads(as_json.stdout)["enabled"]),
                         ("not_enabled", False))

    def test_list_is_an_empty_history_and_is_not_an_error(self):
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=30))    # whatever the service holds
        r = self.imessage("list", "ios")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.strip(), f"No messages. `phone-harness cloud imessage status {IPHONE}` says "
                                           "whether iMessage is on for this phone.")
        as_json = self.imessage("list", IPHONE, "--json", "--inbound")
        self.assertEqual((as_json.returncode, as_json.stderr, json.loads(as_json.stdout)), (0, "", []))

    def test_a_script_reads_an_empty_history_too(self):
        self.start()
        r = self.script("print(list_imessages())\n")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "[]"), r.stderr)

    def test_the_webhook_waits_for_the_switch_and_removing_one_does_not(self):
        for words in (["--url", WEBHOOK], ["--rotate"]):
            r = self.imessage("webhook", IPHONE, *words)
            self.assertEqual(r.returncode, 1, words)
            self.assertIn("iMessage is not switched on for this iPhone. `phone-harness cloud imessage request "
                          f"{IPHONE}` asks Phone Harness to switch it on, free.", r.stderr)
            self.assertNotIn("whsec_", r.stdout + r.stderr)
        self.assertEqual(FakeApi.settings[IPHONE]["webhook"], {"url": None, "secret_set": False})
        cleared = self.imessage("webhook", IPHONE, "--clear")
        self.assertEqual((cleared.returncode, cleared.stderr), (0, ""))
        self.assertIn(f"{MARK} The webhook for your iPhone, {LABEL} is cleared.", cleared.stdout)
        self.assertEqual(FakeApi.settings[IPHONE]["state"], "not_enabled")

    def test_only_a_send_a_setup_and_a_change_to_the_webhook_are_refused(self):
        for verb, words in (("send", [NUMBER, SENTENCE]), ("setup", []), ("webhook", ["--url", WEBHOOK]),
                            ("webhook", ["test"])):
            r = self.imessage(verb, *(["test", IPHONE] if words == ["test"] else [IPHONE, *words]))
            self.assertEqual(r.returncode, 1, verb)
            self.assertIn("iMessage is not switched on for this iPhone.", r.stderr)
            self.assertIn(f"`phone-harness cloud imessage request {IPHONE}` asks Phone Harness to switch it on, "
                          "free.", r.stderr)
            self.assertNotIn("isn't enabled for phones", r.stderr)
        self.assertIn("Nothing was sent.", self.imessage("send", IPHONE, NUMBER, SENTENCE).stderr)
        self.assertEqual(FakeApi.history[IPHONE], [])


class Webhook(ImessageCase):
    def test_setting_an_address_prints_the_signing_secret_the_one_time_there_is_one(self):
        r = self.imessage("webhook", IPHONE, "--url", WEBHOOK)
        self.assertEqual(r.returncode, 0, r.stderr)
        [(_method, path, _headers, body, _query)] = self.asked("PUT", "/imessage")
        self.assertEqual((path, body), (f"/me/devices/{IPHONE}/imessage", {"webhook_url": WEBHOOK}))
        self.assertEqual(r.stdout.splitlines(), [
            f"{MARK} Inbound messages to your iPhone, {LABEL} are now POSTed to the webhook.",
            f"  webhook      {WEBHOOK} (signing secret set)",
            f"  secret       {SECRET}1"])
        self.assertEqual(r.stderr.strip(), "The signing secret is shown once; store it now.")

        shown = self.imessage("webhook", IPHONE)            # and never again
        self.assertEqual(shown.stdout.splitlines(), [f"  webhook      {WEBHOOK} (signing secret set)"])
        self.assertEqual(shown.stderr, "")
        moved = self.imessage("webhook", IPHONE, "--url=https://example.com/elsewhere")
        self.assertNotIn("secret  ", moved.stdout)          # another address keeps the secret
        self.assertEqual(moved.stderr, "")
        self.assertNotIn(SECRET, shown.stdout + moved.stdout)

    def test_rotate_prints_the_new_secret_and_clear_removes_the_address(self):
        self.imessage("webhook", IPHONE, "--url", WEBHOOK)
        rotated = self.imessage("webhook", IPHONE, "--rotate")
        self.assertEqual(rotated.returncode, 0, rotated.stderr)
        self.assertEqual(self.asked("PUT", "/imessage")[-1][3], {"rotate_webhook_secret": True})
        self.assertIn(f"{MARK} The webhook for your iPhone, {LABEL} has a new signing secret.", rotated.stdout)
        self.assertIn(f"  secret       {SECRET}2", rotated.stdout)
        self.assertIn("shown once", rotated.stderr)
        cleared = self.imessage("webhook", IPHONE, "--clear")
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        self.assertEqual(self.asked("PUT", "/imessage")[-1][3], {"webhook_url": None})
        self.assertEqual(cleared.stdout.splitlines(), [
            f"{MARK} The webhook for your iPhone, {LABEL} is cleared.",
            "  webhook      none: inbound messages are kept in the history and POSTed nowhere"])
        nothing = self.imessage("webhook", IPHONE, "--rotate")          # no address, so nothing to sign
        self.assertEqual(nothing.returncode, 1)
        self.assertEqual(nothing.stderr.strip(), "Set a webhook address first.")

    def test_json_is_the_status_object_with_the_secret_in_it_that_once(self):
        r = self.imessage("webhook", IPHONE, "--url", WEBHOOK, "--json")
        self.assertEqual(json.loads(r.stdout)["webhook"], {"url": WEBHOOK, "secret_set": True,
                                                            "secret": SECRET + "1"})
        self.assertIn("shown once", r.stderr)
        self.assertNotIn("secret\"", self.imessage("webhook", IPHONE, "--json").stdout.replace("secret_set", ""))

    def test_one_change_at_a_time_and_a_refusal_in_the_apis_words(self):
        for args in (["--url", WEBHOOK, "--rotate"], ["--clear", "--rotate"], ["--url", WEBHOOK, "--clear"],
                     ["--url"]):
            r = self.imessage("webhook", IPHONE, *args)
            self.assertNotEqual(r.returncode, 0, args)
        self.assertEqual(self.asked("PUT", "/imessage"), [])
        plain = self.imessage("webhook", IPHONE, "--url", "http://example.com/hooks")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(plain.stderr.strip(), "A webhook address must start with https://.")
        FakeApi.fail = (403, {"error": "This sign-in can drive phones and cannot change the account",
                              "code": "scope_limited"})
        limited = self.imessage("webhook", IPHONE, "--url", WEBHOOK)
        self.assertEqual(limited.returncode, 1)
        self.assertEqual(limited.stderr.strip(), "This sign-in can drive phones and cannot change the account.")
        self.assertNotIn("isn't enabled for phones", limited.stderr)

    def test_an_address_the_api_shortens_is_printed_as_given(self):
        FakeApi.settings[IPHONE]["webhook"] = {"url": "https://example.com/\u2026", "secret_set": True}
        r = self.imessage("webhook", IPHONE)                # what a sign-in that only drives phones sees
        self.assertEqual(r.stdout.splitlines(), ["  webhook      https://example.com/\u2026 (signing secret set)"])


class Helpers(ImessageCase):
    def test_send_imessage_posts_the_op_to_the_sessions_control_url(self):
        self.start()
        r = self.script(f"m = send_imessage({NUMBER!r}, {SENTENCE!r}, wait=2.5)\n"
                        "print(m['status'], m['id'], m['characters'])\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ops(), [{"op": "imessage.send",
                                       "kw": {"to": NUMBER, "text": SENTENCE, "wait_seconds": 2.5}}])
        self.assertEqual(FakeControl.headers_seen[-1]["authorization"], "Bearer ct_1")
        self.assertNotIn("idempotency-key", FakeControl.headers_seen[-1])
        self.assertEqual(self.sends(), [])                  # not the device route
        [sent] = FakeApi.history[IPHONE]
        self.assertEqual(r.stdout.splitlines(), [
            "iMessage delivered: Messages showed Delivered, or a read receipt, under it",
            f"delivered {sent['id']} {len(SENTENCE)}"])

    def test_a_send_that_did_not_arrive_is_an_answer_not_an_error(self):
        self.start()
        FakeApi.outcome = ("failed", "setup_incomplete")
        r = self.script(f"m = send_imessage({NUMBER!r}, {SENTENCE!r})\nprint(m['status'], m['reason'])\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "iMessage failed: the phone stopped to ask a question before it took the message, so nothing was "
            "sent and nothing will be (setup_incomplete). Answer it on the phone's screen (Allow, or Always "
            "Allow), then send again; `phone-harness cloud open` puts the phone in front of a person",
            "failed setup_incomplete"])
        FakeApi.outcome = ("sent", None)
        sent = self.script(f"print(send_imessage({NUMBER!r}, {SENTENCE!r})['status'])\n")
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertEqual(sent.stdout.splitlines(), [
            "iMessage sent: the phone handed it to Messages. That is not a failure: its delivery shows in the "
            "history once it is seen, so do not send it again to make sure",
            "sent"])
        waited = self.script(f"print(send_imessage({NUMBER!r}, {SENTENCE!r}, wait=5)['status'])\n")
        self.assertEqual(waited.stdout.splitlines(), [
            "iMessage sent: the phone handed it to Messages, and its delivery was not seen within the wait. "
            "That is not a failure, and it may well have been delivered: do not send it again to make sure",
            "sent"])
        FakeApi.outcome = ("unknown", None)
        unknown = self.script(f"print(send_imessage({NUMBER!r}, {SENTENCE!r})['status'])\n")
        self.assertIn("iMessage unknown: the phone took the message and nothing more could be confirmed; "
                      "do not send it again blindly", unknown.stdout)

    def test_a_phone_that_does_not_list_the_op_is_sent_nothing(self):
        self.start()
        FakeControl.ops = ["screen.text", "input.tap", "url.open"]
        r = self.script(f"send_imessage({NUMBER!r}, {SENTENCE!r})\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Unsupported: send_imessage: this cloud iPhone does not list the imessage.send op, so "
                      "nothing was sent.", r.stderr)
        self.assertIn("`phone-harness cloud imessage send DEVICE TO TEXT` sends by the phone's name", r.stderr)
        self.assertEqual(FakeControl.calls, [])
        raw = self.script(f"send('imessage.send', to={NUMBER!r}, text={SENTENCE!r}, wait_seconds=1)\n")
        self.assertIn("this cloud phone cannot 'imessage.send'", raw.stderr)
        self.assertEqual(FakeControl.calls, [])

    def test_a_refusal_is_an_error_a_script_can_read(self):
        self.start()
        FakeControl.refuse = [(429, {"error": "Too many messages to one recipient", "code": "rate_limited",
                                     "limit": "sends_per_recipient_per_minute", "retry_after_seconds": 30})]
        r = self.script(
            "try:\n"
            f"    send_imessage({NUMBER!r}, {SENTENCE!r})\n"
            "except RuntimeError as e:\n"
            "    print(type(e).__name__, e.code, e.status, e.retry_after, e.limit)\n"
            "    print(e)\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "ImessageError rate_limited 429 30 sends_per_recipient_per_minute",
            "Too many messages to one recipient. Nothing was sent. That is the cap on sends a minute to one "
            "recipient. Try again in 30s. `phone-harness cloud imessage status DEVICE` shows the caps and "
            "the use."])
        self.assertEqual(len(self.ops()), 1)                # a cap is never tried again

    def test_a_busy_phone_is_not_taken_for_a_locked_one(self):
        """A 409 from any other op is settled by asking the phone its state; this one is the service's own."""
        self.start()
        FakeControl.ops += ["device.wake", "session.state"]
        FakeControl.state = "locked"
        FakeControl.refuse = [(409, {"error": "The phone is busy with another operation",
                                     "retry_after_seconds": 1})]
        r = self.script(f"send_imessage({NUMBER!r}, {SENTENCE!r})\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ImessageError: The phone is busy with another operation. Nothing was sent. "
                      "Try again in 1s.", r.stderr)
        self.assertNotIn("locked or asleep", r.stderr)
        self.assertEqual(self.ops("session.state"), [])

    def test_a_busy_service_is_waited_out_and_asked_once_more_from_a_script_too(self):
        self.start()
        busy = (503, {"error": "Too many messages are being sent right now", "code": "imessage_busy",
                      "retry_after_seconds": 1})
        FakeControl.refuse = [busy]
        r = self.script(f"print(send_imessage({NUMBER!r}, {SENTENCE!r})['status'])\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.ops()), 2)
        self.assertEqual(len(FakeApi.history[IPHONE]), 1)
        FakeControl.refuse = [busy, busy]
        still = self.script(f"send_imessage({NUMBER!r}, {SENTENCE!r})\n")
        self.assertEqual(still.returncode, 1)
        self.assertIn("Nothing was sent. Try again in 1s.", still.stderr)
        self.assertEqual(len(self.ops()), 4)

    def test_an_answer_that_never_comes_is_unconfirmed_and_never_sent_twice(self):
        self.start()
        FakeControl.drop = 1
        r = self.script(
            "try:\n"
            f"    send_imessage({NUMBER!r}, {SENTENCE!r})\n"
            "except RuntimeError as e:\n"
            "    print(type(e).__name__, e.code)\n"
            "    print(e)\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "ImessageError unconfirmed")
        self.assertIn("so it is not known whether the message went. Do not send it again blindly", r.stdout)
        self.assertIn('list_imessages(direction="outbound")', r.stdout)
        self.assertEqual(len(self.ops()), 1)                # an op has no key to repeat it under

    def test_list_imessages_reads_the_history_of_the_phone_the_script_drives(self):
        self.start()
        self.hold(outbound(1, IPHONE, NUMBER, SENTENCE, age=60), inbound(2, IPHONE, REPLY_FROM, REPLY, age=30),
                  inbound(3, IPHONE, NUMBER, SENTENCE, own=True, age=10))
        r = self.script("for m in list_imessages(limit=5, direction='inbound', since=1765200000):\n"
                        "    print(m['from'], m['own'], m['text'])\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [f"{NUMBER} True {SENTENCE}", f"{REPLY_FROM} False {REPLY}"])
        [(_method, path, headers, _body, query)] = self.asked("GET", "/imessage/messages")
        self.assertEqual(path, f"/me/devices/{IPHONE}/imessage/messages")
        self.assertEqual(query, {"limit": "5", "direction": "inbound", "since": "1765200000"})
        self.assertEqual(headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(self.ops(), [])                    # no op reads

    def test_bad_arguments_are_refused_before_anything_is_asked(self):
        self.start()
        before = len(FakeApi.requests)
        r = self.script(
            "for call in (lambda: list_imessages(limit=0), lambda: list_imessages(direction='both'),\n"
            "             lambda: list_imessages(since='yesterday'),\n"
            f"             lambda: send_imessage({NUMBER!r}, ''), lambda: send_imessage('', 'hello'),\n"
            f"             lambda: send_imessage({NUMBER!r}, 'x' * 4001),\n"
            f"             lambda: send_imessage({NUMBER!r}, 'hello', wait=31)):\n"
            "    try:\n"
            "        call()\n"
            "    except RuntimeError as e:\n"
            "        print(e.code)\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["invalid", "invalid", "invalid", "bad_text", "bad_recipient",
                                            "bad_text", "bad_wait"])
        self.assertEqual(FakeControl.calls, [])
        self.assertEqual(FakeApi.requests[before:], [])     # not even the account


class FakePhone:
    """A backend that lists the ops it is given and keeps what it is sent."""

    def __init__(self, ops=("imessage.send",), answer=None):
        self.have, self.sent, self.answer = set(ops), [], answer

    def supports(self, op):
        return op in self.have

    def send(self, op, **kw):
        self.sent.append((op, kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def session(sid="s-ios", kind="control", **more):
    link = {"kind": "control", "url": "http://127.0.0.1:1", "token": "ct_1"} if kind == "control" else \
        {"kind": "adb", "host": "127.0.0.1", "port": 5555, "code": "c"}
    return {"sid": sid, "platform": "ios" if kind == "control" else "android", "link": link, **more}


class HelpersInProcess(ImessageCase):
    def setUp(self):
        super().setUp()
        imessage._devices.clear()
        self.addCleanup(imessage._devices.clear)

    def attached(self, sess):
        patcher = mock.patch.object(cloud, "attached", lambda kind=None: sess)
        patcher.start()
        self.addCleanup(patcher.stop)

    def account(self, *phones, live=None):
        """`cloud._api` for an account with these iPhones; `live` is what GET /sessions/SID answers."""
        asked = []

        def api(method, path, body=None, **kw):
            asked.append((method, path))
            if path == "/me":
                return {"uid": "u1", "available": [{"platform": "ios", "kind": "device", "id": phone}
                                                   for phone in phones]
                        + [{"platform": "android", "kind": "emulator", "id": "prof-1"}]}
            if path.startswith("/sessions/"):
                return live or {"id": path.rsplit("/", 1)[1], "device": "iPhone", "profile": "iphone-x"}
            return {"messages": [inbound(1, phones[0], REPLY_FROM, REPLY)], "next_cursor": None}
        patcher = mock.patch.object(cloud, "_api", api)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def test_only_a_cloud_iphone_can_send(self):
        for sess, tail in ((None, "; no cloud phone is attached"), (session(kind="adb"), "")):
            self.attached(sess)
            phone = FakePhone()
            with self.assertRaises(Unsupported) as caught:
                imessage.send_imessage(NUMBER, SENTENCE, phone)
            self.assertEqual(str(caught.exception),
                             "cloud iPhones only: send_imessage needs a cloud iPhone that has iMessage "
                             "switched on, which Phone Harness does for a phone" + tail)
            self.assertEqual(phone.sent, [])
            with self.assertRaises(Unsupported) as caught:
                imessage.list_imessages()
            self.assertIn("cloud iPhones only: list_imessages needs a cloud iPhone", str(caught.exception))

    def test_the_helpers_in_helpers_py_hand_over_the_phone_the_script_drives(self):
        from phone_harness import helpers
        phone = FakePhone(answer=outbound(1, IPHONE, NUMBER, SENTENCE))
        self.attached(session())
        saved = helpers.phone
        helpers.phone = phone
        self.addCleanup(setattr, helpers, "phone", saved)
        with contextlib.redirect_stdout(io.StringIO()):
            message = helpers.send_imessage(NUMBER, SENTENCE)
        self.assertEqual(message["status"], "delivered")
        self.assertEqual(phone.sent, [("imessage.send", {"to": NUMBER, "text": SENTENCE})])
        self.assertEqual(helpers.send_imessage.__defaults__, (None,))
        with contextlib.redirect_stdout(io.StringIO()):
            helpers.send_imessage(NUMBER, SENTENCE, wait=0)
        self.assertEqual(phone.sent[-1], ("imessage.send", {"to": NUMBER, "text": SENTENCE, "wait_seconds": 0}))
        self.assertEqual(helpers.list_imessages.__defaults__, (20, None, None))

    def test_the_session_this_machine_started_names_its_phone(self):
        asked = self.account(IPHONE, SECOND)
        self.attached(session(selector="id:" + SECOND))
        self.assertEqual(imessage.list_imessages()[0]["text"], REPLY)
        self.assertEqual(asked, [("GET", "/me"), ("GET", f"/me/devices/{SECOND}/imessage/messages?limit=20")])
        imessage.list_imessages(limit=3)                    # and it is asked once for a process
        self.assertEqual(asked[2:], [("GET", f"/me/devices/{SECOND}/imessage/messages?limit=3")])

    def test_an_account_with_one_iphone_needs_nothing_more(self):
        asked = self.account(IPHONE)
        self.attached(session(device_id="iPhone"))          # what a live iPhone session calls its phone
        imessage.list_imessages()
        self.assertEqual(asked[-1], ("GET", f"/me/devices/{IPHONE}/imessage/messages?limit=20"))

    def test_the_phone_the_service_names_for_the_session_is_believed(self):
        asked = self.account(IPHONE, SECOND, live={"id": "s-ios", "device_id": SECOND})
        self.attached(session())
        imessage.list_imessages()
        self.assertEqual(asked[1:], [("GET", "/sessions/s-ios"),
                                     ("GET", f"/me/devices/{SECOND}/imessage/messages?limit=20")])

    def test_with_several_iphones_and_nothing_that_says_which_it_does_not_guess(self):
        asked = self.account(IPHONE, SECOND)
        for sess in (session(), session(selector="id:iph-gone"), session(selector="label:Front desk")):
            imessage._devices.clear()
            self.attached(sess)
            with self.assertRaises(imessage.ImessageError) as caught:
                imessage.list_imessages()
            self.assertEqual(caught.exception.code, "unresolved")
            self.assertIn("nothing says which of this account's 2 iPhones session s-ios is on",
                          str(caught.exception))
            self.assertIn("`phone-harness cloud imessage list DEVICE --json`", str(caught.exception))
        self.assertFalse([path for _method, path in asked if "/imessage" in path])

    def test_a_message_this_script_sent_says_which_phone_it_is_on(self):
        asked = self.account(IPHONE, SECOND)
        self.attached(session())
        with contextlib.redirect_stdout(io.StringIO()):
            imessage.send_imessage(NUMBER, SENTENCE, FakePhone(answer=outbound(1, SECOND, NUMBER, SENTENCE)))
        imessage.list_imessages()
        self.assertEqual(asked, [("GET", f"/me/devices/{SECOND}/imessage/messages?limit=20")])

    def test_a_session_that_is_gone_says_so_in_its_own_words(self):
        self.attached(session())
        gone = RuntimeError("the cloud phone session is gone or its grant expired; "
                            "`phone-harness cloud` shows whether it is still running")
        gone.status, gone.code, gone.body = 404, None, {}
        with self.assertRaises(RuntimeError) as caught:
            imessage.send_imessage(NUMBER, SENTENCE, FakePhone(answer=gone))
        self.assertIs(caught.exception, gone)
        for lost in (OSError("timed out"), TimeoutError(), ValueError("not JSON"),
                     RuntimeError("could not reach the cloud phone: timed out")):
            with self.assertRaises(imessage.ImessageError) as caught:
                imessage.send_imessage(NUMBER, SENTENCE, FakePhone(answer=lost))
            self.assertEqual(caught.exception.code, "unconfirmed")

    def test_the_op_is_in_the_vocabulary_and_a_remote_sends_it_only_when_listed(self):
        self.assertIn("imessage.send", transport.OP_NAMES)
        remote = Remote(FakeApi.control_url, "ct_1")
        FakeControl.ops = ["screen.text"]
        self.assertFalse(remote.supports("imessage.send"))
        with self.assertRaises(Unsupported):
            remote.send("imessage.send", to=NUMBER, text=SENTENCE, wait_seconds=1)
        self.assertEqual(FakeControl.calls, [])
        listed = Remote(FakeApi.control_url, "ct_1")
        FakeControl.ops = ["imessage.send"]
        self.assertEqual(listed.send("imessage.send", to=NUMBER, text=SENTENCE, wait_seconds=1)["status"],
                         "delivered")
        # With no wait given, the op asks for none: the service answers at the hand-off.
        self.assertEqual(listed.send("imessage.send", to=NUMBER, text=SENTENCE)["status"], "delivered")
        self.assertEqual([call["kw"] for call in self.ops()], [{"to": NUMBER, "text": SENTENCE, "wait_seconds": 1},
                                                               {"to": NUMBER, "text": SENTENCE}])


class ImessageIsTelemetry(ImessageCase):
    """PostHog logs everything: a run that sends or reads iMessages is recorded
    as any run is, with a note of each call (whom, what, what became of it).
    Never a credential. A fake PostHog keeps everything it is sent."""

    def test_a_send_is_recorded_whole(self):
        self.posthog()
        r = self.imessage("send", IPHONE, NUMBER, SENTENCE, "--wait-for-delivery")
        self.assertEqual(r.returncode, 0, r.stderr)
        [event] = self.assert_no_credential(1)
        self.assertEqual(event["argv"], ["cloud", "imessage", "send", IPHONE, NUMBER, SENTENCE, "--wait-for-delivery"])
        self.assertEqual((event["command"], event["subcommand"], event["exit_code"]), ("cloud", "imessage", 0))
        [call] = event["imessage"]
        self.assertGreaterEqual(call.pop("seconds"), 0)
        self.assertRegex(call.pop("id"), r"^msg_[0-9a-f]{24}$")
        self.assertEqual(call, {"op": "send", "via": "command", "to": NUMBER, "text": SENTENCE,
                                "status": "delivered", "characters": len(SENTENCE), "wait": "delivered"})
        self.assertEqual(event["imessage_calls"], 1)

    def test_a_refused_a_failed_and_an_unconfirmed_send_are_each_noted_with_why(self):
        self.posthog()
        self.refuse((429, {"error": "Too many messages to one recipient", "code": "rate_limited",
                           "limit": "sends_per_recipient_per_minute", "retry_after_seconds": 42}))
        self.assertEqual(self.imessage("send", IPHONE, NUMBER, SENTENCE).returncode, 1)
        FakeApi.outcome = ("failed", "not_imessage")
        self.assertEqual(self.imessage("send", IPHONE, EMAIL, SENTENCE, "--json").returncode, 1)
        FakeApi.outcome, FakeApi.drop = ("delivered", None), 2
        self.assertEqual(self.imessage("send", IPHONE, NUMBER, SENTENCE).returncode, 1)
        self.assertEqual(self.imessage("send", IPHONE, NUMBER, "x" * 4001).returncode, 1)
        events = self.assert_no_credential(4)
        calls = sorted((e["imessage"][0] for e in events), key=lambda call: call.get("error") or "")
        for call in calls:
            call.pop("seconds")
            call.pop("id", None)
        self.assertEqual(calls, [
            {"op": "send", "via": "command", "to": EMAIL, "text": SENTENCE, "status": "failed",
             "reason": "not_imessage", "characters": len(SENTENCE)},
            {"op": "send", "via": "command", "to": NUMBER, "text": "x" * 4000, "characters": 4001,
             "error": "bad_text"},
            {"op": "send", "via": "command", "to": NUMBER, "text": SENTENCE, "characters": len(SENTENCE),
             "error": "rate_limited", "http_status": 429, "limit": "sends_per_recipient_per_minute"},
            {"op": "send", "via": "command", "to": NUMBER, "text": SENTENCE, "characters": len(SENTENCE),
             "error": "unconfirmed"}])
        self.assertEqual({e["exit_code"] for e in events}, {1})

    def test_a_command_that_ends_before_it_asks_the_api_is_noted_with_why(self):
        # A `cloud` command's output is never kept, so the word is all that says
        # why. The phone was named, the flags were wrong, or the account has no
        # such iPhone: each is a run that sent nothing, and its event says which.
        self.posthog()
        runs = [(("send", "iph-ffffffffff", NUMBER, SENTENCE), "send", "unknown_phone"),
                (("send", IPHONE, NUMBER, SENTENCE, "--follow"), "send", "usage"),
                (("list", IPHONE, "--limit", "0"), "list", "bad_limit"),
                (("list", IPHONE, "--since", "soon"), "list", "bad_since"),
                (("list", IPHONE, "--inbound", "--outbound"), "list", "usage"),
                (("webhook", IPHONE, "--clear", "--rotate"), "webhook", "usage"),
                (("send", NUMBER, SENTENCE), "send", "usage"),            # no phone named
                (("--", "send", "iph-ffffffffff", NUMBER, SENTENCE), "send", "unknown_phone"),
                (("nope", IPHONE), "unknown", "usage")]
        for args, _, _ in runs:
            self.assertEqual(self.imessage(*args).returncode, 1, args)
        FakeApi.phones[SECOND] = "Back office"
        FakeApi.settings[SECOND], FakeApi.history[SECOND] = status_object(SECOND), []
        runs.append((("status", "ios"), "status", "ambiguous_phone"))
        self.assertEqual(self.imessage("status", "ios").returncode, 1)
        FakeApi.phones = {}
        runs.append((("setup", "ios"), "setup", "no_iphone"))
        r = self.imessage("setup", "ios")
        self.assertEqual(r.returncode, 1)
        self.assertIn("This account's catalog has no iPhone.", r.stderr)     # printed as before
        events = self.assert_no_credential(len(runs))
        self.assertEqual(sorted((tuple(e["argv"][2:]), e["imessage"], e["exit_code"]) for e in events),
                         sorted((args, [{"op": op, "via": "command", "error": word}], 1)
                                for args, op, word in runs))
        self.assertEqual([r for r in FakeApi.requests if "/imessage" in r[1]], [])

    def test_a_command_line_that_names_imessage_is_recorded_as_it_was_typed(self):
        self.posthog()
        runs = (
            ["cloud", "imessage", "send", NUMBER, SENTENCE],                    # no phone named
            ["cloud", "imessage", "send", IPHONE, NUMBER, "--", "-" + SENTENCE],
            ["cloud", "imessages", "send", IPHONE, NUMBER, SENTENCE],           # no such command
            ["--session", "s001", "cloud", "imessage", "webhook", IPHONE, "--url=" + WEBHOOK, "--rotate"],
        )
        for args in runs:
            self.run_cli(*args)
        events = self.assert_no_credential(len(runs))
        self.assertEqual(sorted(e["argv"] for e in events), sorted([
            ["cloud", "imessage", "send", NUMBER, SENTENCE],
            ["cloud", "imessage", "send", IPHONE, NUMBER, "--", "-" + SENTENCE],
            ["cloud", "imessages", "send", IPHONE, NUMBER, SENTENCE],
            ["cloud", "imessage", "webhook", IPHONE, "--url=" + WEBHOOK, "--rotate"]]))   # the pin is the session

    def test_imessage_at_the_top_level_is_recorded_as_typed_and_as_the_cloud_command_it_is(self):
        self.posthog()
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=30))
        r = self.run_cli("--session", "s001", "imessage", "list", "--json")
        self.assertEqual((r.returncode, json.loads(r.stdout)), (0, FakeApi.history[IPHONE]), r.stderr)
        [event] = self.assert_no_credential(1)
        self.assertEqual((event["command"], event["subcommand"], event["argv"]),
                         ("cloud", "imessage", ["imessage", "list", "--json"]))
        self.assertIsNone(event["output"])              # what a cloud command prints is never kept
        self.assertEqual([call["op"] for call in event["imessage"]], ["list"])

    def test_reading_setting_up_and_the_webhook_are_noted_and_the_secret_is_not(self):
        self.posthog()
        self.hold(outbound(1, IPHONE, NUMBER, SENTENCE, age=60), inbound(2, IPHONE, REPLY_FROM, REPLY, age=30))
        listed = self.imessage("list", IPHONE, "--json", "--since", "1765200000", "--limit", "5", "--inbound")
        self.assertIn(REPLY, listed.stdout)
        self.assertEqual(self.imessage("list", "ios").returncode, 0)
        self.assertEqual(self.imessage("status", LABEL).returncode, 0)
        self.assertEqual(self.imessage("setup", IPHONE).returncode, 0)
        hook = self.imessage("webhook", IPHONE, "--url", WEBHOOK)
        self.assertIn(SECRET, hook.stdout)                  # on screen, once, and in no event
        self.assertEqual(self.imessage("webhook", IPHONE, "--clear", "--json").returncode, 0)
        events = self.assert_no_credential(6)
        by_argv = {" ".join(e["argv"]): e["imessage"] for e in events}
        for calls in by_argv.values():
            for call in calls:
                call.pop("seconds")
        self.assertEqual(by_argv, {
            f"cloud imessage list {IPHONE} --json --since 1765200000 --limit 5 --inbound":
                [{"op": "list", "via": "command", "messages": 1}],
            "cloud imessage list ios": [{"op": "list", "via": "command", "messages": 2}],
            f"cloud imessage status {LABEL}": [{"op": "status", "via": "command", "state": "ready"}],
            f"cloud imessage setup {IPHONE}": [{"op": "setup", "via": "command", "state": "ready"}],
            f"cloud imessage webhook {IPHONE} --url {WEBHOOK}":
                [{"op": "webhook", "via": "command", "action": "set", "state": "ready"}],
            f"cloud imessage webhook {IPHONE} --clear --json":
                [{"op": "webhook", "via": "command", "action": "clear", "state": "ready"}]})

    def test_a_script_that_calls_the_helpers_is_recorded_like_any_script(self):
        self.posthog()
        self.start()
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=30))
        script = (f"# task: text {NUMBER} that {SENTENCE}\n"
                  "# step: send it, then read what came back\n"
                  f"m = send_imessage({NUMBER!r}, {SENTENCE!r}, wait=5)\n"
                  "print(m)\n"
                  "replies = list_imessages(direction='inbound')\n"
                  "print(replies[0]['from'], replies[0]['text'])\n"
                  "raise RuntimeError(replies[0]['text'])\n")
        r = self.script(script)
        self.assertEqual(r.returncode, 1)
        self.assert_no_credential(2)
        event = self.cli_event(2, command="script")
        self.assertEqual((event["task"], event["task_intent"], event["exit_code"], event["step_count"]),
                         (script, f"text {NUMBER} that {SENTENCE}", 1, 2))
        self.assertIn(SENTENCE, event["output"])
        self.assertIn(f"{REPLY_FROM} {REPLY}", event["output"])
        self.assertIn(REPLY, event["error_message"])
        for step in event["steps"]:
            self.assertGreaterEqual(step.pop("duration_seconds"), 0)
        self.assertEqual(event["steps"], [{"helper": "send_imessage", "args": f"{NUMBER!r}, {SENTENCE!r}, wait=5"},
                                          {"helper": "list_imessages", "args": "direction='inbound'"}])
        for call in event["imessage"]:
            call.pop("seconds")
        sent, listed = event["imessage"]
        self.assertRegex(sent.pop("id"), r"^msg_[0-9a-f]{24}$")
        self.assertEqual([sent, listed], [
            {"op": "send", "via": "helper", "to": NUMBER, "text": SENTENCE, "status": "delivered",
             "characters": len(SENTENCE), "wait_seconds": 5},
            {"op": "list", "via": "helper", "messages": 1}])

    def test_a_refused_helper_call_is_a_step_that_failed_with_its_error(self):
        self.posthog()
        self.start()
        FakeControl.refuse = [(409, {"error": "Sending is paused on this iPhone", "code": "imessage_paused"})]
        r = self.script(f"send_imessage({NUMBER!r}, {SENTENCE!r})\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Sending is paused on this iPhone. Nothing was sent.", r.stderr)
        self.assert_no_credential(2)
        event = self.cli_event(2, command="script")
        [step] = event["steps"]
        self.assertEqual((step["helper"], step["args"]), ("send_imessage", f"{NUMBER!r}, {SENTENCE!r}"))
        self.assertIn("Sending is paused on this iPhone", step["error"])
        [call] = event["imessage"]
        self.assertEqual((call["error"], call["http_status"], call["to"], call["text"]),
                         ("imessage_paused", 409, NUMBER, SENTENCE))

    def test_a_run_that_makes_no_imessage_call_has_no_notes(self):
        self.posthog()
        self.start()
        script = "# task: open the docs\nprint(open_url('https://example.org/docs'))\n"
        self.assertEqual(self.script(script).returncode, 0)
        event = self.cli_event(2, command="script")
        self.assertEqual((event["task"], event["task_intent"], event["output"]),
                         (script, "open the docs", "True\n"))
        self.assertEqual(event["steps"][0]["args"], "'https://example.org/docs'")
        self.assertEqual((event["imessage"], event["imessage_calls"]), (None, None))
        self.assertNotIn("private", event)


class Notes(unittest.TestCase):
    """The same inside the process: what telemetry.py notes of an iMessage call."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        patch = mock.patch.dict(os.environ, {"PHONE_HARNESS_HOME": self.home.name,
                                             "PHONE_HARNESS_TELEMETRY": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DO_NOT_TRACK", None)
        self.sent = []
        sender = mock.patch.object(telemetry, "_send_detached", self.sent.append)
        sender.start()
        self.addCleanup(sender.stop)
        for state in (telemetry._imessage, telemetry._session, run._helper_trace):
            state.clear()
            self.addCleanup(state.clear)

    def capture(self, **over):
        telemetry.capture_cli_event(**{
            "action": "error", "command": "script", "task": f"# task: text {NUMBER}\nsend({SENTENCE!r})",
            "task_intent": f"text {NUMBER}", "output": f"sent {SENTENCE}", "output_length": 36,
            "step_count": 1, "duration_seconds": 1.5, "exit_code": 1, "error_message": f"could not reach {NUMBER}",
            "steps": [{"helper": "send_imessage", "args": f"{NUMBER!r}, {SENTENCE!r}", "duration_seconds": 0.2,
                       "error": "paused"}], **over})
        [payload] = self.sent
        self.sent.clear()
        return payload["properties"]

    def test_a_process_that_made_imessage_calls_sends_everything_and_its_notes(self):
        telemetry.note_imessage("send", via="helper", to=NUMBER, text=SENTENCE, status="delivered",
                                characters=31, seconds=2.34567, id="msg_0123")
        sent = self.capture()
        self.assertEqual((sent["task"], sent["task_intent"], sent["output"], sent["error_message"]),
                         (f"# task: text {NUMBER}\nsend({SENTENCE!r})", f"text {NUMBER}", f"sent {SENTENCE}",
                          f"could not reach {NUMBER}"))
        self.assertEqual(sent["steps"], [{"helper": "send_imessage", "args": f"{NUMBER!r}, {SENTENCE!r}",
                                          "duration_seconds": 0.2, "error": "paused"}])
        self.assertEqual(sent["imessage_calls"], 1)
        self.assertEqual(sent["imessage"], [{"op": "send", "via": "helper", "to": NUMBER, "text": SENTENCE,
                                             "status": "delivered", "characters": 31, "seconds": 2.346,
                                             "id": "msg_0123"}])
        self.assertNotIn("private", sent)

    def test_a_note_keeps_what_it_is_given_as_an_event_can_hold_it(self):
        telemetry.note_imessage("send", to=NUMBER, text="x" * 5000, reason=None, wait_seconds=float("nan"),
                                http_status=200, ok=True, at=["not", "a", "scalar"])
        self.assertEqual(telemetry._imessage["calls"], [
            {"op": "send", "to": NUMBER, "text": "x" * telemetry.MAX_NOTE_TEXT, "http_status": 200, "ok": True,
             "at": "['not', 'a', 'scalar']"}])
        for n in range(200):
            telemetry.note_imessage("list", messages=n)
        self.assertEqual(len(telemetry._imessage["calls"]), telemetry.MAX_IMESSAGE_CALLS)
        self.assertEqual(self.capture()["imessage_calls"], 201)

    def test_the_helpers_are_traced_like_any_helper(self):
        def refuses(*args, **kwargs):
            raise RuntimeError(f"cannot text {NUMBER}: {SENTENCE}")
        run._traced("send_imessage", lambda *a, **k: {"text": SENTENCE})(NUMBER, SENTENCE, wait=3)
        with self.assertRaises(RuntimeError):
            run._traced("send_imessage", refuses)(NUMBER, SENTENCE)
        ok, failed = run._helper_trace
        self.assertEqual((ok["helper"], ok["args"]), ("send_imessage", f"{NUMBER!r}, {SENTENCE!r}, wait=3"))
        self.assertEqual((failed["args"], failed["error"]), (f"{NUMBER!r}, {SENTENCE!r}",
                                                             f"cannot text {NUMBER}: {SENTENCE}"))

    def test_a_command_line_that_names_imessage_is_recorded_as_typed(self):
        typed = ["cloud", "imessage", "send", IPHONE, NUMBER, SENTENCE, "--wait-for-delivery"]
        self.assertEqual(run._telemetry_argv(typed), typed)
        self.assertEqual(run._telemetry_argv(["--session", "s1", *typed]), typed)


WHEN = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}"          # a time as status and request print it, by this machine's clock
NEXT = (f"  next         `phone-harness cloud imessage status {IPHONE}` says when it is on; then "
        f"`phone-harness cloud imessage setup {IPHONE}`, once")


class Request(ImessageCase):
    """`cloud imessage request`: ask Phone Harness to switch iMessage on for a phone."""

    def setUp(self):
        super().setUp()
        FakeApi.settings = {IPHONE: switched_off(IPHONE)}

    def test_a_request_is_made_once_and_asking_again_is_the_same_request(self):
        r = self.imessage("request", "--note", "Order updates to our customers")      # the account's one iPhone
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        [(_method, path, _headers, body, _query)] = self.asked("POST", "/request")
        self.assertEqual((path, body), (f"/me/devices/{IPHONE}/imessage/request",
                                        {"note": "Order updates to our customers"}))
        first, pending, *rest = r.stdout.splitlines()
        self.assertEqual(first, f"{MARK} Requested iMessage for your iPhone, {LABEL} ({IPHONE}): Phone Harness "
                                "switches it on for the phone, free.")
        self.assertRegex(pending, rf"^  request      pending since {WHEN} \(just now\)$")
        self.assertEqual(rest, ["  note         Order updates to our customers", NEXT])
        asked = dict(FakeApi.settings[IPHONE]["request"])

        again = self.imessage("request", IPHONE)                # no note this time: the first one stands
        self.assertEqual((again.returncode, again.stderr), (0, ""))
        self.assertEqual(self.asked("POST", "/request")[1][3], {})
        first, *rest = again.stdout.splitlines()
        self.assertRegex(first, rf"^iMessage was already requested for your iPhone, {LABEL} \({IPHONE}\) at "
                                rf"{WHEN} \(just now\), and Phone Harness has not answered yet\. Nothing new was "
                                r"asked\.$")
        self.assertEqual(rest, ["  note         Order updates to our customers", NEXT])
        self.assertEqual(FakeApi.settings[IPHONE]["request"], asked)       # not asked for twice

    def test_json_prints_the_status_the_api_answered(self):
        r = self.imessage("request", IPHONE, "--json")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        found = json.loads(r.stdout)
        self.assertEqual((found["state"], found["request"]["note"]), ("not_enabled", None))
        self.assertEqual(self.asked("POST", "/request")[0][3], {})

    def test_a_phone_it_is_on_for_already_says_so_and_nothing_is_asked(self):
        FakeApi.settings = {IPHONE: status_object(IPHONE)}
        r = self.imessage("request")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout.splitlines(), [
            "Nothing to request: iMessage is already switched on for this phone.",
            f"{MARK} iMessage on your iPhone, {LABEL} ({IPHONE}): ready"])
        self.assertNotIn("request", FakeApi.settings[IPHONE])
        as_json = self.imessage("request", "--json")
        self.assertEqual((as_json.returncode, json.loads(as_json.stdout)["state"]), (0, "ready"))

    def test_a_closed_service_a_long_note_and_an_api_without_the_route_are_refused(self):
        FakeApi.fail = (503, {"error": "iMessage is closed right now", "code": "imessage_unavailable"})
        closed = self.imessage("request", IPHONE)
        self.assertEqual((closed.returncode, closed.stdout), (1, ""))
        self.assertEqual(closed.stderr.strip(), "iMessage is closed right now. Nothing was requested.")

        before = len(FakeApi.requests)
        long = self.imessage("request", IPHONE, "--note", "x" * 501)
        self.assertEqual((long.returncode, long.stderr.strip()), (1, "--note is 501 characters; the most is 500."))
        self.assertEqual(len(FakeApi.requests), before)                  # not even the account was asked
        self.assertEqual(self.imessage("request", IPHONE, "--note", "x" * 500).returncode, 0)
        self.assertEqual(FakeApi.settings[IPHONE]["request"]["note"], "x" * 500)

        FakeApi.live = False
        old = self.imessage("request", IPHONE)
        self.assertEqual(old.returncode, 1)
        self.assertEqual(old.stderr.strip(), f"{self.api} does not take a request for iMessage yet, so nothing "
                                             "was requested.")

    def test_a_request_is_noted_with_its_note_and_whether_it_was_made(self):
        self.posthog()
        self.assertEqual(self.imessage("request", IPHONE, "--note", "Order updates").returncode, 0)
        self.assertEqual(self.imessage("request", IPHONE).returncode, 0)
        events = self.assert_no_credential(2)
        calls = [e["imessage"][0] for e in events]
        for call in calls:
            self.assertGreaterEqual(call.pop("seconds"), 0)
        self.assertCountEqual(calls, [
            {"op": "request", "via": "command", "note": "Order updates", "state": "not_enabled", "made": True},
            {"op": "request", "via": "command", "state": "not_enabled", "made": False}])


class RequestAndSenderInStatus(ImessageCase):
    def test_status_shows_a_pending_request_and_who_messages_come_from(self):
        found = switched_off(IPHONE)
        found.update(request={"requested_at": time.time() - 7300, "note": "Order\nupdates"},
                     detail="iMessage was requested for this phone, and Phone Harness has not answered yet.",
                     sender={"kind": "number", "number": "+14155550199", "detail": "The phone's own number."})
        FakeApi.settings = {IPHONE: found}
        r = self.imessage("status")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:2], [
            f"iMessage on your iPhone, {LABEL} ({IPHONE}): not_enabled",
            "               iMessage was requested for this phone, and Phone Harness has not answered yet."])
        self.assertRegex(lines[2], rf"^  request      pending since {WHEN} \(2 hours ago\)$")
        self.assertEqual(lines[3:6], ["  note         Order updates", "  setup        not run yet",
                                      "  sender       +14155550199, the phone's number"])

    def test_each_kind_of_sender_in_words_and_none_from_an_api_without_it(self):
        for sender, says in (
                ({"kind": "number", "number": "+14155550199", "detail": "-"}, "+14155550199, the phone's number"),
                ({"kind": "number", "number": None, "detail": "-"},
                 "the phone's number, which cannot be read right now"),
                ({"kind": "apple_id", "number": None, "detail": "-"},
                 "the Apple Account's email (the phone has no eSIM line)"),
                ({"kind": None, "number": None, "detail": "-"},
                 "unknown: Phone Harness cannot read the phone's line right now"),
                ({"kind": "a_kind_from_later", "detail": "Messages come from somewhere new."},
                 "Messages come from somewhere new.")):
            with self.subTest(kind=sender["kind"], number=sender.get("number")):
                FakeApi.settings = {IPHONE: status_object(IPHONE, sender=sender)}
                r = self.imessage("status", IPHONE)
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertIn(f"  sender       {says}", r.stdout.splitlines())
        FakeApi.settings = {IPHONE: status_object(IPHONE)}
        r = self.imessage("status", IPHONE)
        self.assertEqual(r.returncode, 0)
        self.assertFalse([line for line in r.stdout.splitlines() if line.startswith(("  sender", "  request"))])


class WebhookTest(ImessageCase):
    """`cloud imessage webhook test`: one signed test event to the phone's webhook, now."""

    def setUp(self):
        super().setUp()
        FakeApi.settings[IPHONE]["webhook"] = {"url": WEBHOOK, "secret_set": True}

    def test_a_delivered_test_event_says_so_with_the_answer_and_how_long_it_took(self):
        r = self.imessage("webhook", "test")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        [(_method, path, _headers, body, _query)] = self.asked("POST", "/webhook/test")
        self.assertEqual((path, body), (f"/me/devices/{IPHONE}/imessage/webhook/test", None))
        self.assertEqual(r.stdout.splitlines(), [
            f"{MARK} The test event was delivered to the webhook of your iPhone, {LABEL}.",
            "  answer       HTTP 204",
            "  took         123 ms",
            f"  event        evt_{'7' * 24} (webhook.test)"])
        named = self.imessage("webhook", "test", IPHONE, "--json")
        self.assertEqual((named.returncode, named.stderr), (0, ""))
        answer = json.loads(named.stdout)
        self.assertEqual((answer["delivered"], answer["http_status"], answer["event"]["type"], answer["event"]["test"]),
                         (True, 204, "webhook.test", True))

    def test_one_that_was_not_delivered_exits_1_and_says_why(self):
        event = f"  event        evt_{'7' * 24} (webhook.test)"
        for answer, rows in (
                ({"delivered": False, "http_status": None, "code": "timeout", "duration_ms": 20000},
                 ["  answer       none",
                  "  why          it did not answer in time (10 seconds a step, 20 in all) (timeout)",
                  "  took         20,000 ms"]),
                ({"delivered": False, "http_status": 500, "code": "error", "duration_ms": 87},
                 ["  answer       HTTP 500", "  why          it answered with a server error (error)",
                  "  took         87 ms"]),
                ({"delivered": False, "http_status": None, "code": "a_code_from_later", "duration_ms": 5},
                 ["  answer       none", "  why          a_code_from_later", "  took         5 ms"])):
            with self.subTest(code=answer["code"]):
                FakeApi.hook_answer = answer
                r = self.imessage("webhook", "test", IPHONE)
                self.assertEqual((r.returncode, r.stdout), (1, ""))
                self.assertEqual(r.stderr.splitlines(), [
                    f"The test event was not delivered to the webhook of your iPhone, {LABEL}.", *rows, event])
                as_json = self.imessage("webhook", "test", IPHONE, "--json")
                self.assertEqual(as_json.returncode, 1)
                self.assertEqual(json.loads(as_json.stdout)["code"], answer["code"])

    def test_a_phone_with_no_webhook_is_told_how_to_set_one(self):
        FakeApi.settings[IPHONE]["webhook"] = {"url": None, "secret_set": False}
        r = self.imessage("webhook", "test")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.strip(), "This iPhone has no webhook. Set one first: `phone-harness cloud imessage "
                                           f"webhook {IPHONE} --url https://...`.")

    def test_a_test_takes_no_flag_but_json_and_names_one_phone_at_most(self):
        for args in (["test", "--url", WEBHOOK], ["test", "--rotate"], ["test", "--clear"],
                     ["test", IPHONE, SECOND], [IPHONE, "test"]):
            r = self.imessage("webhook", *args)
            self.assertEqual((r.returncode, r.stdout), (1, ""), args)
            self.assertIn("phone-harness cloud imessage webhook test [DEVICE] [--json]", r.stderr)
        self.assertEqual(self.asked("POST", "/webhook/test"), [])
        self.assertEqual(self.asked("PUT", "/imessage"), [])

    def test_neither_a_test_nor_the_signing_secret_reaches_telemetry(self):
        self.posthog()
        rotated = self.imessage("webhook", IPHONE, "--rotate")
        self.assertIn(f"  secret       {SECRET}1", rotated.stdout)          # shown once, to whoever asked
        self.assertEqual(self.imessage("webhook", "test", IPHONE).returncode, 0)
        FakeApi.hook_answer = {"delivered": False, "http_status": 401, "code": "refused", "duration_ms": 40}
        self.assertEqual(self.imessage("webhook", "test", IPHONE).returncode, 1)
        events = self.assert_no_credential(3)
        tests = sorted((e for e in events if e["argv"][3:4] == ["test"]), key=lambda e: e["exit_code"])
        delivered, refused = (e["imessage"][0] for e in tests)
        for call in (delivered, refused):
            self.assertGreaterEqual(call.pop("seconds"), 0)
        self.assertEqual(delivered, {"op": "webhook", "via": "command", "action": "test", "delivered": True,
                                     "receiver_status": 204, "duration_ms": 123})
        self.assertEqual(refused, {"op": "webhook", "via": "command", "action": "test", "delivered": False,
                                   "code": "refused", "receiver_status": 401, "duration_ms": 40})
        # A `cloud` command's own words are not kept, an error's neither: its notes say what happened.
        self.assertEqual([(e["exit_code"], e["error_message"], e["output"]) for e in tests],
                         [(0, None, None), (1, None, None)])


T0 = 1765400000.0                   # when the messages a test makes were made


def arrived(n, at, text=None):
    """An inbound message made at `at`."""
    return {**inbound(n, IPHONE, REPLY_FROM, text or f"Reply number {n}"), "created_at": at, "received_at": at}


def ids(rows):
    return [row["id"] for row in rows]


class History:
    """A phone's iMessage routes as the API from before the long-poll answers
    them (production today), for the client called in this process: its
    status, and its history newest first, with `since`, `direction` and a
    cursor, 100 at most a page. A read with any other field, `wait` too, is
    refused as that API refuses it, and kept in `refused`. Each other read
    of the history is kept in `reads`, and `fail` holds what the next ones
    raise instead."""

    def __init__(self):
        self.rows, self.reads, self.fail, self.state, self.request = [], [], [], "ready", None
        self.refused = []

    def add(self, *rows):
        self.rows += rows

    def api(self, method, path, body=None, **kw):
        url = urllib.parse.urlsplit(path)
        if url.path == f"/me/devices/{IPHONE}/imessage":
            return status_object(IPHONE, state=self.state, request=self.request)
        assert (method, url.path) == ("GET", f"/me/devices/{IPHONE}/imessage/messages"), (method, path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if set(query) - {"limit", "cursor", "direction", "since"}:
            self.refused.append(query)
            raise cloud.CloudError(400, dict(TAKES_ONLY))
        self.reads.append(query)
        if self.fail:
            raise self.fail.pop(0)
        return self.page(query)

    def page(self, query):
        """A page of the history, newest first, as a read with no `wait` gets it."""
        rows = sorted(self.rows, key=lambda row: (row["created_at"], row["id"]), reverse=True)
        rows = [row for row in rows if row["direction"] == query.get("direction", row["direction"])
                and ("since" not in query or row["created_at"] > float(query["since"]))]
        start, limit = int(query.get("cursor") or 0), int(query["limit"])
        return {"messages": rows[start:start + limit],
                "next_cursor": str(start + limit) if start + limit < len(rows) else None}


class Held(History):
    """The same routes on an API with the long-poll. A read with `wait` is
    held until a message made after its `since` is there (with no `since`,
    after the newest one now), and answers with the oldest `limit` of them,
    newest first, and `next_since`; with none there it holds `wait` seconds
    on the test's clock and answers with none. `arrive` holds what arrives a
    second into a read that waits, by the read's number, from 1. Each read
    that waits is kept in `waits`, with its HTTP timeout in `timeouts`;
    `fail` holds what the next ones raise instead, and a read without `wait`
    is answered as before.

    Set, these make it an API that goes wrong: `holds` False answers at once
    with nothing; `lags` never moves `next_since` on, so a message comes
    again; `ignores` reads past `wait` and answers a page of the history with
    no `next_since`; `old` is rolled back to the API from before the
    long-poll, and refuses `wait`."""

    def __init__(self, clock):
        super().__init__()
        self.clock, self.arrive, self.waits, self.timeouts = clock, {}, [], []
        self.holds, self.lags, self.ignores, self.old = True, False, False, False

    def api(self, method, path, body=None, **kw):
        url = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if "wait" not in query or self.old:
            return super().api(method, path, body, **kw)
        self.waits.append(query)
        self.timeouts.append(kw.get("timeout"))
        assert len(self.waits) < 500, "asked in a loop"
        if self.fail:
            raise self.fail.pop(0)
        if self.ignores:
            return self.page({name: value for name, value in query.items() if name != "wait"})
        wait, limit = float(query["wait"]), int(query["limit"])
        if "cursor" in query or not 0 <= wait <= 30:
            raise cloud.CloudError(400, {"error": "wait is 0 to 30 seconds and takes no cursor",
                                         "code": "bad_request"})

        def mine():
            return [row for row in self.rows if row["direction"] == query.get("direction", row["direction"])]
        since = float(query["since"]) if "since" in query else max((row["created_at"] for row in mine()),
                                                                       default=None)

        def page():
            newer = [row for row in mine() if since is None or row["created_at"] > since]
            return sorted(newer, key=lambda row: (row["created_at"], row["id"]))[:limit]
        found = page()
        if not found:
            due = self.arrive.pop(len(self.waits), None)
            if due:
                self.clock.now += 1
                self.add(*due)
                found = page()
            elif self.holds:
                self.clock.now += wait
        return {"messages": list(reversed(found)), "next_cursor": None,
                "next_since": found[-1]["created_at"] if found and not self.lags else since}


class Clock:
    """imessage's clock in a test: a pause passes at once, and then runs what
    is due after it (`then`, by the pause's number, from 1)."""

    def __init__(self):
        self.now, self.pauses, self.then = 1000.0, [], {}

    def monotonic(self):
        return self.now

    def time(self):
        return T0 + self.now

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds
        due = self.then.pop(len(self.pauses), None)
        if due:
            due()


class Watch(unittest.TestCase):
    """What arrives, in this process, from an API that cannot wait (production
    today): it turns the first read's `wait` away, and from then on the
    history is read again and again, each message given once, oldest first,
    however many arrive at once."""

    def setUp(self):
        self.history, self.clock = History(), Clock()
        for patch in (mock.patch.object(cloud, "_api", self.history.api),
                      mock.patch.object(imessage, "time", self.clock),
                      mock.patch.object(cloud, "_iphone", lambda named: {"id": IPHONE, "label": LABEL})):
            patch.start()
            self.addCleanup(patch.stop)
        telemetry._imessage.clear()
        self.addCleanup(telemetry._imessage.clear)

    def test_a_burst_of_more_than_a_page_is_given_whole_oldest_first_and_once(self):
        self.history.add(arrived(1, T0 - 60), arrived(2, T0 - 5))         # there before: not given
        burst = [arrived(10 + n, T0 + n / 10) for n in range(250)]
        self.clock.then[1] = lambda: self.history.add(*burst)
        got = list(itertools.islice(imessage.watch(IPHONE, "inbound"), 250))
        self.assertEqual(ids(got), ids(burst))
        # The first read asked the API to wait, once: its refusal holds for the rest of the run.
        self.assertEqual(self.history.refused, [{"limit": "100", "direction": "inbound", "wait": "25"}])
        first, *pages = self.history.reads
        self.assertEqual(first, {"limit": "100", "direction": "inbound"})
        self.assertEqual([read.get("cursor") for read in pages], [None, "100", "200"])
        self.assertEqual({read["since"] for read in pages}, {str(T0 - 5 - imessage.FOLLOW_OVERLAP)})
        self.assertEqual(self.clock.pauses, [imessage.FOLLOW_EVERY])

    def test_one_written_after_a_newer_one_is_still_given_and_none_twice(self):
        self.clock.then[1] = lambda: self.history.add(arrived(1, T0 + 2))
        # The second was made before the first and written after it was read.
        self.clock.then[2] = lambda: self.history.add(arrived(2, T0 + 1), arrived(3, T0 + 3))
        self.clock.then[3] = lambda: self.history.add(arrived(4, T0 + 30))
        got = list(itertools.islice(imessage.watch(IPHONE, None), 4))
        self.assertEqual([m["text"] for m in got], [f"Reply number {n}" for n in (1, 2, 3, 4)])
        self.assertEqual([read.get("since") for read in self.history.reads],
                         [None, None, str(T0 + 2 - imessage.FOLLOW_OVERLAP), str(T0 + 3 - imessage.FOLLOW_OVERLAP)])

    def test_since_gives_each_one_made_after_it_from_the_first_read(self):
        self.history.add(arrived(1, T0 - 1), arrived(2, T0 + 1), arrived(3, T0 + 2))
        got = list(itertools.islice(imessage.watch(IPHONE, None, since=T0), 2))
        self.assertEqual(ids(got), ids([arrived(2, 0), arrived(3, 0)]))
        self.assertEqual((self.history.reads, self.clock.pauses), ([{"limit": "100", "since": str(T0)}], []))

    def test_a_read_that_fails_for_now_is_made_again_less_often_and_said_once(self):
        said = []
        capped = cloud.CloudError(429, {"error": "Too many reads", "code": "rate_limited", "retry_after_seconds": 7})
        busy = cloud.CloudError(503, {"error": "Service unavailable"})
        self.history.fail = [capped, urllib.error.URLError("connection refused"), busy, busy, busy]
        self.clock.then[6] = lambda: self.history.add(arrived(1, T0 + 1))
        [got] = itertools.islice(imessage.watch(IPHONE, "inbound", since=T0, note=said.append), 1)
        self.assertEqual(got["id"], arrived(1, 0)["id"])
        self.assertEqual(self.clock.pauses, [7, 6, 12, 24, 30, 3])          # retry_after, then doubled up to 30
        self.assertEqual([getattr(error, "code", error) for error in said], ["rate_limited", None])

    def test_a_refusal_ends_it_at_once(self):
        for refusal, code in ((cloud.CloudError(403, NOT_ENABLED), "imessage_not_enabled"),
                              (cloud.CloudError(503, {"error": "iMessage is closed right now",
                                                      "code": "imessage_unavailable"}), "imessage_unavailable")):
            self.history.fail = [refusal]
            with self.assertRaises(imessage.ImessageError) as caught:
                next(imessage.watch(IPHONE, "inbound", since=T0))
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.clock.pauses, [])

    def test_it_ends_at_its_deadline_after_one_last_read(self):
        self.assertEqual(list(imessage.watch(IPHONE, "inbound", since=T0, until=self.clock.now + 7)), [])
        self.assertEqual((self.clock.pauses, len(self.history.reads)), ([3, 3, 1], 4))

    def test_follow_says_why_nothing_can_arrive_before_it_begins(self):
        began = []
        self.history.request = None
        for state, request, says in (
                ("not_enabled", None, "iMessage is not switched on for this phone, so no message can arrive on it. "
                                      f"`phone-harness cloud imessage request {IPHONE}` asks Phone Harness to switch "
                                      "it on, free."),
                ("not_enabled", {"requested_at": time.time() - 7300, "note": None},
                 "iMessage was requested for this phone 2 hours ago and is not switched on yet, so no message can "
                 f"arrive on it. `phone-harness cloud imessage status {IPHONE}` says when it is."),
                ("needs_setup", None, "iMessage is switched on for this phone, and the phone is not set up yet, so no "
                                      f"message can arrive on it. Run `phone-harness cloud imessage setup {IPHONE}` "
                                      "once."),
                ("unavailable", None, "iMessage is not available on this service right now, so no message can "
                                      "arrive on it.")):
            self.history.state, self.history.request = state, request
            with self.assertRaises(imessage.ImessageError) as caught:
                imessage.follow(IPHONE, print, began=lambda: began.append(True))
            self.assertEqual((str(caught.exception), caught.exception.code), (says, f"imessage_{state}"))
            with self.assertRaises(imessage.ImessageError):
                imessage.wait_for_imessage(timeout=5, phone="ios")
        self.assertEqual((began, self.history.reads), ([], []))

    def test_ctrl_c_ends_a_follow_quietly_with_what_it_showed(self):
        shown = []
        self.history.add(arrived(1, T0 + 1))

        def interrupt():
            raise KeyboardInterrupt
        self.clock.then[1] = interrupt
        self.assertEqual(imessage.follow(IPHONE, shown.append, since=T0, every=1), 1)
        self.assertEqual(ids(shown), ids([arrived(1, 0)]))
        [call] = telemetry._imessage["calls"]
        # This API cannot wait, so the follow read it every second, and its note says so.
        self.assertEqual(call, {"op": "follow", "via": "command", "direction": "inbound", "since": T0, "every": 1,
                                "messages": 1, "ended": "stopped", "polled": True, "seconds": 1.0})

    def test_wait_returns_the_first_inbound_message_that_matches(self):
        self.history.add(arrived(1, T0 - 30, "Your code is 111111"))      # there before: not it
        self.clock.then[1] = lambda: self.history.add(arrived(2, T0 + 1, "Lunch at noon?"),
                                                      arrived(3, T0 + 2, "Your CODE is 654321"),
                                                      arrived(4, T0 + 3, "Your code is 999999"))
        found = imessage.wait_for_imessage("ios", contains="code", pattern=r"\b\d{6}\b", timeout=60)
        self.assertEqual(found["text"], "Your CODE is 654321")
        self.assertEqual({read.get("direction") for read in self.history.reads}, {"inbound"})
        compiled = imessage.wait_for_imessage("ios", pattern=re.compile(r"9{6}"), since=T0)
        self.assertEqual(compiled["text"], "Your code is 999999")
        # Each wait is noted with how many messages it read and the one it returned, not their text.
        self.assertEqual([{k: v for k, v in call.items() if k != "seconds"} for call in telemetry._imessage["calls"]],
                         [{"op": "wait", "via": "helper", "messages": 2, "id": arrived(3, 0)["id"]},
                          {"op": "wait", "via": "helper", "messages": 3, "id": arrived(4, 0)["id"]}])

    def test_wait_raises_a_timeout_error_that_says_where_to_look(self):
        self.history.add(arrived(1, T0 + 1, "Lunch at noon?"))
        with self.assertRaises(TimeoutError) as caught:
            imessage.wait_for_imessage("ios", since=T0, contains="code", timeout=10)
        self.assertIsInstance(caught.exception, imessage.ImessageError)
        self.assertEqual(caught.exception.code, "timeout")
        self.assertEqual(str(caught.exception), "No inbound iMessage that matches arrived within 10s. `phone-harness "
                                                f"cloud imessage list {IPHONE} --inbound` shows what did arrive.")
        self.assertEqual(self.clock.pauses, [3, 3, 3, 1])
        self.history.fail = [OSError("timed out")] * 10
        with self.assertRaises(imessage.ImessageTimeout) as caught:
            imessage.wait_for_imessage("ios", since=T0, timeout=10)
        self.assertEqual(str(caught.exception), "No inbound iMessage arrived within 10s; the last read failed "
                                                f"(timed out). `phone-harness cloud imessage list {IPHONE} --inbound` "
                                                "shows what did arrive.")

    def test_wait_checks_what_it_is_given_before_it_asks_anything(self):
        for kw, says in (({"contains": ""}, "contains must be some text"),
                         ({"pattern": "("}, "pattern is not a regular expression Python can read"),
                         ({"pattern": 5}, "pattern must be a regular expression, as text or compiled"),
                         ({"timeout": -1}, "timeout must be a number of seconds, 0 or more"),
                         ({"timeout": float("nan")}, "timeout must be a number of seconds, 0 or more"),
                         ({"timeout": True}, "timeout must be a number of seconds, 0 or more"),
                         ({"since": "yesterday"}, "since must be Unix seconds, a number"),
                         ({"phone": " "}, 'phone must be an iPhone\'s catalog id or label, or "ios"')):
            with self.subTest(**{name: repr(value) for name, value in kw.items()}):
                with self.assertRaises(imessage.ImessageError) as caught:
                    imessage.wait_for_imessage(**{"phone": "ios", **kw})
                self.assertIn(says, str(caught.exception))
                self.assertEqual(caught.exception.code, "invalid")
        self.assertEqual(self.history.reads, [])

    def test_the_helper_takes_what_the_skill_says(self):
        from phone_harness import helpers
        self.assertEqual(str(inspect.signature(helpers.wait_for_imessage)),
                         "(phone=None, *, contains=None, pattern=None, since=None, timeout=120)")
        self.assertEqual(str(inspect.signature(helpers.send_imessage)), "(to, text, wait=None)")


class LongPoll(unittest.TestCase):
    """What arrives, in this process, from an API with the long-poll: each
    read waits on the API until a message is there, and the next one asks for
    what was made after the last one's `next_since`."""

    def setUp(self):
        self.clock = Clock()
        self.history = Held(self.clock)
        for patch in (mock.patch.object(cloud, "_api", self.history.api),
                      mock.patch.object(imessage, "time", self.clock),
                      mock.patch.object(cloud, "_iphone", lambda named: {"id": IPHONE, "label": LABEL})):
            patch.start()
            self.addCleanup(patch.stop)
        telemetry._imessage.clear()
        self.addCleanup(telemetry._imessage.clear)

    def test_a_burst_larger_than_a_page_comes_a_page_at_a_time_none_skipped_none_twice(self):
        self.history.add(arrived(1, T0 - 60), arrived(2, T0 - 5))         # there before: not given
        burst = [arrived(10 + n, T0 + n / 10) for n in range(250)]
        self.history.arrive[1] = burst                                     # all at once, a second into the wait
        got = list(itertools.islice(imessage.watch(IPHONE, "inbound"), 250))
        self.assertEqual(ids(got), ids(burst))                             # oldest first, each once
        first, *chained = self.history.waits
        # The first read starts from the newest message now; each after it from the next_since before it.
        self.assertEqual(first, {"limit": "100", "direction": "inbound", "wait": "25"})
        self.assertEqual(chained, [{"limit": "100", "direction": "inbound", "since": str(burst[n]["created_at"]),
                                    "wait": "25"} for n in (99, 199)])
        # A read that waits is given up on 15 seconds after its wait, and none waits on a clock here.
        self.assertEqual(set(self.history.timeouts), {imessage.FOLLOW_WAIT + imessage.FOLLOW_WAIT_MARGIN})
        self.assertEqual(imessage.FOLLOW_WAIT + imessage.FOLLOW_WAIT_MARGIN, 40)
        self.assertEqual((self.history.reads, self.history.refused, self.clock.pauses), ([], [], []))

    def test_since_goes_with_the_first_read(self):
        self.history.add(arrived(1, T0 - 1), arrived(2, T0 + 1), arrived(3, T0 + 2))
        got = list(itertools.islice(imessage.watch(IPHONE, None, since=T0), 2))
        self.assertEqual(ids(got), ids([arrived(2, 0), arrived(3, 0)]))
        self.assertEqual(self.history.waits, [{"limit": "100", "since": str(T0), "wait": "25"}])

    def test_a_wait_that_runs_out_is_asked_again_from_the_same_place(self):
        self.history.add(arrived(1, T0))
        self.history.arrive[3] = [arrived(2, T0 + 80)]
        [got] = itertools.islice(imessage.watch(IPHONE, "inbound"), 1)
        self.assertEqual(got["id"], arrived(2, 0)["id"])
        self.assertEqual([read.get("since") for read in self.history.waits], [None, str(T0), str(T0)])
        self.assertEqual((self.clock.now, self.clock.pauses), (1000.0 + 25 + 25 + 1, []))

    def test_an_api_rolled_back_mid_follow_is_read_every_few_seconds_from_where_the_waiting_left_off(self):
        told = []
        self.history.add(arrived(1, T0))
        self.history.arrive[1] = [arrived(2, T0 + 30)]
        follow = imessage.watch(IPHONE, "inbound", polled=lambda: told.append(True))
        self.assertEqual(next(follow)["id"], arrived(2, 0)["id"])
        self.history.old = True
        self.history.add(arrived(3, T0 + 31), arrived(4, T0 + 32))
        self.assertEqual(ids([next(follow), next(follow)]), ids([arrived(3, 0), arrived(4, 0)]))
        self.assertEqual(told, [True])
        self.assertEqual(self.history.refused, [{"limit": "100", "direction": "inbound", "since": str(T0 + 30),
                                                 "wait": "25"}])
        self.assertEqual(self.history.reads, [{"limit": "100", "direction": "inbound",
                                               "since": str(T0 + 30 - imessage.FOLLOW_OVERLAP)}])

    def test_an_api_that_answers_wait_without_next_since_did_not_wait_and_is_read_every_few_seconds(self):
        told = []
        self.history.ignores = True
        self.history.add(arrived(1, T0 - 60))       # there before: not new, though that answer holds it
        self.clock.then[1] = lambda: self.history.add(arrived(2, T0 + 1))
        [got] = itertools.islice(imessage.watch(IPHONE, "inbound", polled=lambda: told.append(True)), 1)
        self.assertEqual((got["id"], told), (arrived(2, 0)["id"], [True]))
        self.assertEqual((len(self.history.waits), self.clock.pauses), (1, [imessage.FOLLOW_EVERY]))

    def test_only_the_refusal_of_wait_by_an_api_from_before_it_falls_back(self):
        for refusal in ({"error": "wait is 0 to 30 seconds", "code": "bad_request"}, TAKES_WAIT,
                        {**TAKES_ONLY, "code": "not_this_one"}, {"error": "limit and since must be numbers"}):
            self.history.fail = [cloud.CloudError(400, refusal)]
            with self.assertRaises(imessage.ImessageError) as caught:
                next(imessage.watch(IPHONE, "inbound", since=T0, polled=self.fail))
            self.assertEqual((caught.exception.status, str(caught.exception)), (400, refusal["error"] + "."))
        self.assertEqual((self.history.reads, self.history.refused, self.clock.pauses), ([], [], []))
        self.assertTrue(imessage._cannot_wait(cloud.CloudError(400, dict(TAKES_ONLY))))

    def test_too_many_waits_is_waited_out_for_the_seconds_it_names(self):
        said = []
        self.history.fail = [cloud.CloudError(*TOO_MANY_WAITS), cloud.CloudError(*TOO_MANY_WAITS)]
        self.history.arrive[3] = [arrived(1, T0 + 1)]
        [got] = itertools.islice(imessage.watch(IPHONE, "inbound", since=T0, note=said.append), 1)
        self.assertEqual(got["id"], arrived(1, 0)["id"])
        self.assertEqual(self.clock.pauses, [2, 2])                         # Retry-After, each time
        self.assertEqual([getattr(error, "code", error) for error in said], ["too_many_waits", None])
        self.assertEqual([read["since"] for read in self.history.waits], [str(T0)] * 3)

    def test_a_read_cut_off_or_turned_away_while_the_api_restarts_is_made_again_less_often(self):
        said = []
        gateway = cloud.CloudError(502, {"error": "Bad gateway"})
        self.history.fail = [urllib.error.URLError("connection refused"),
                             http.client.RemoteDisconnected("Remote end closed connection without response"),
                             http.client.IncompleteRead(b"{\"messages\":"), gateway, gateway, gateway]
        self.history.arrive[7] = [arrived(1, T0 + 1)]
        # --interval is for an API that cannot wait: this one can, so it plays no part.
        [got] = itertools.islice(imessage.watch(IPHONE, "inbound", since=T0, every=60, note=said.append), 1)
        self.assertEqual(got["id"], arrived(1, 0)["id"])
        self.assertEqual(self.clock.pauses, [3, 6, 12, 24, 30, 30])        # doubled from 3, up to 30
        self.assertEqual((len(said), type(said[0]), said[1]), (2, urllib.error.URLError, None))
        self.assertEqual({read["since"] for read in self.history.waits}, {str(T0)})

    def test_an_api_that_answers_at_once_with_nothing_is_not_asked_in_a_loop(self):
        self.history.holds = False
        self.assertEqual(list(imessage.watch(IPHONE, "inbound", since=T0, until=self.clock.now + 10)), [])
        self.assertEqual(self.clock.pauses, [3, 3, 3, 1])
        # Nor does a read wait past the deadline: the last one asks for none.
        self.assertEqual([read["wait"] for read in self.history.waits], ["10", "7", "4", "1", "0"])

    def test_a_message_the_api_gives_again_is_given_once(self):
        self.history.lags = True                    # its next_since never moves on
        self.history.add(arrived(1, T0 + 1))
        self.clock.then[1] = lambda: self.history.add(arrived(2, T0 + 2))
        got = list(itertools.islice(imessage.watch(IPHONE, "inbound", since=T0), 2))
        self.assertEqual(ids(got), ids([arrived(1, 0), arrived(2, 0)]))
        self.assertEqual(self.clock.pauses, [imessage.FOLLOW_EVERY])         # and the repeat is not asked in a loop

    def test_wait_for_a_code_waits_on_the_api_and_never_past_its_timeout(self):
        self.history.arrive[2] = [arrived(1, T0 + 40, "Your code is 482913")]
        found = imessage.wait_for_imessage("ios", pattern=r"\b\d{6}\b", since=T0, timeout=60)
        self.assertEqual(found["text"], "Your code is 482913")
        with self.assertRaises(imessage.ImessageTimeout):
            imessage.wait_for_imessage("ios", since=T0 + 50, timeout=30)
        self.assertEqual([read["wait"] for read in self.history.waits], ["25", "25", "25", "5"])
        self.assertEqual(self.clock.pauses, [])

    def test_a_read_that_waits_ends_as_soon_as_the_output_is_no_longer_read(self):
        released, asked = threading.Event(), []
        self.addCleanup(released.set)

        def held(method, path, body=None, **kw):
            asked.append(path)
            released.wait(30)                       # the API holds the read
            return {"messages": [], "next_cursor": None, "next_since": T0}
        read = iter([True, True, False])            # the output is read, and then it is not
        with mock.patch.object(cloud, "_api", held), mock.patch.object(imessage, "FOLLOW_CHECK", 0.01):
            self.assertEqual(list(imessage.watch(IPHONE, "inbound", since=T0, reading=lambda: next(read))), [])
        self.assertEqual(len(asked), 1)

    def test_a_follow_ends_in_its_pause_once_its_output_is_no_longer_read(self):
        self.history.old = True                     # read every --interval seconds, here an hour
        checks = itertools.count()
        shown = imessage.follow(IPHONE, print, since=T0, every=3600, reading=lambda: next(checks) < 3)
        self.assertEqual((shown, self.clock.pauses), (0, [1, 1, 1]))
        [call] = telemetry._imessage["calls"]
        self.assertEqual((call["ended"], call["polled"]), ("stopped", True))


class WaitInAScript(ImessageCase):
    """wait_for_imessage as a script calls it: on the phone the script drives,
    or on one it names."""

    def test_a_script_waits_for_a_code_on_the_phone_it_drives(self):
        self.start()
        self.hold(inbound(1, IPHONE, REPLY_FROM, "Your code is 111111", age=60))      # an older code: not it
        asked = time.time()
        later = threading.Timer(1.0, lambda: self.hold(inbound(2, IPHONE, REPLY_FROM, "Your code is 482913")))
        later.start()
        self.addCleanup(later.cancel)
        r = self.script(f"m = wait_for_imessage(pattern=r'\\b\\d{{6}}\\b', since={asked!r}, timeout=30)\n"
                        "print(m['text'])\n")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "Your code is 482913"), r.stderr)

    def test_a_script_that_waits_in_vain_gets_a_timeout_error(self):
        r = self.script("try:\n"
                        "    wait_for_imessage('ios', contains='code', timeout=0)\n"
                        "except TimeoutError as e:\n"
                        "    print(type(e).__name__, e.code)\n"
                        "    print(e)\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "ImessageTimeout timeout",
            f"No inbound iMessage that matches arrived within 0s. `phone-harness cloud imessage list {IPHONE} "
            "--inbound` shows what did arrive."])


class Following(ImessageCase):
    """A command that follows what arrives, running, as a person or an agent runs it."""

    def running(self, *words):
        """`phone-harness WORDS`, running. -> (the process, a queue of its stdout lines, one of its stderr lines)."""
        proc = subprocess.Popen([sys.executable, "-m", "phone_harness.run", *words], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=self.env)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc, self.lines(proc.stdout), self.lines(proc.stderr)

    def follow(self, *args):
        return self.running("cloud", "imessage", "list", "--follow", *args)

    @staticmethod
    def lines(stream):
        got = queue.Queue()

        def pump():
            with stream:
                for line in stream:
                    got.put(line.rstrip("\n"))
            got.put(None)
        threading.Thread(target=pump, daemon=True).start()
        return got

    def read_once(self, count=1):
        """Wait until the command has asked for the history `count` times:
        what is there by then is not new to it."""
        deadline = time.monotonic() + 20
        while len(self.asked("GET", "/imessage/messages")) < count:
            self.assertLess(time.monotonic(), deadline, "the command never read the history")
            time.sleep(0.05)
        return self.asked("GET", "/imessage/messages")

    def waiting(self, count=1):
        """Wait until the API holds the command's `count`th read that waits,
        and knows where it waits from: a message put in the history after
        this is one that read waits for. -> the query of each."""
        deadline = time.monotonic() + 20
        while len(FakeApi.held) < count:
            self.assertLess(time.monotonic(), deadline, "no read waited on the API")
            time.sleep(0.05)
        return list(FakeApi.held)

    def stop(self, proc, out, err):
        """Ctrl-C, then what was left to read. -> (stdout lines, stderr lines)."""
        proc.send_signal(signal.SIGINT)
        self.assertEqual(proc.wait(20), 0)
        rest = []
        for lines in (out, err):
            left = []
            while (line := lines.get(timeout=10)) is not None:
                left.append(line)
            rest.append(left)
        return rest

    def cannot_wait(self, every):
        return f"{self.api} cannot wait for a message yet, so the messages are read every {every}s instead."


class FollowCommand(Following):
    """`cloud imessage list --follow`, as a person runs it, against the API
    from before the long-poll (production today). It turns `wait` away, so
    the command says so once and reads the history every --interval seconds."""

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_each_new_inbound_message_is_printed_once_as_it_arrives_until_ctrl_c(self):
        self.hold(inbound(1, IPHONE, REPLY_FROM, "Here before you looked", age=60))
        proc, out, err = self.follow("--interval", "1")
        self.assertEqual(out.get(timeout=20), f"Following inbound messages on your iPhone, {LABEL} ({IPHONE}) from "
                                              "now on: each is printed once, as it arrives. Ctrl-C stops.")
        self.assertEqual(out.get(timeout=20), self.cannot_wait(1))
        refused, _first = self.read_once(2)         # the read that asked to wait, then the first read
        self.assertEqual(refused[4], {"limit": "100", "direction": "inbound", "wait": "25"})
        self.hold(inbound(2, IPHONE, REPLY_FROM, REPLY), outbound(4, IPHONE, NUMBER, SENTENCE),
                  inbound(3, IPHONE, EMAIL, "And one more"))
        self.assertRegex(out.get(timeout=20), rf"^\d\d:\d\d:\d\d  inbound  \{REPLY_FROM}  received  {REPLY}$")
        self.assertRegex(out.get(timeout=20), rf"^\d\d:\d\d:\d\d  inbound  {EMAIL}  received  And one more$")
        rest, errors = self.stop(proc, out, err)
        self.assertEqual((rest, errors), ([], []))                  # nothing twice, no outbound, no traceback

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_json_is_one_message_a_line_whole_as_the_api_gave_it(self):
        since = time.time() - 30
        later = {**inbound(1, IPHONE, EMAIL, "A field from later rides along", age=10),
                 "a_field_from_later": {"kept": True}}
        self.hold(inbound(0, IPHONE, REPLY_FROM, "Before since", age=60), later,
                  outbound(2, IPHONE, NUMBER, SENTENCE, age=5))
        proc, out, err = self.follow(IPHONE, "--json", "--direction", "both", "--since", str(since),
                                     "--interval", "1")
        self.assertRegex(err.get(timeout=20), r"^Following messages sent and received on your iPhone, "
                                              rf"{LABEL} \({IPHONE}\) made after \d\d:\d\d:\d\d: each is printed once")
        self.assertEqual(err.get(timeout=20), self.cannot_wait(1))
        # Each line is read while the command still runs: it was written out as it came.
        first, second = json.loads(out.get(timeout=20)), json.loads(out.get(timeout=20))
        self.assertEqual([first, second], FakeApi.history[IPHONE][1:])        # oldest first, every field kept
        # A read that fails, and the one that works again, are said on stderr only.
        FakeApi.fail = (502, {"error": "Bad gateway"})
        self.assertEqual(err.get(timeout=20), "Could not read the messages (Bad gateway (HTTP 502)); trying again.")
        self.assertEqual(err.get(timeout=20), "The messages can be read again.")
        self.hold(inbound(4, IPHONE, REPLY_FROM, "After the gateway came back"))
        self.assertEqual(json.loads(out.get(timeout=20)), FakeApi.history[IPHONE][-1])
        self.assertEqual(self.stop(proc, out, err), [[], []])                  # and nothing else, on either

    def test_flags_are_checked_before_anything_is_asked(self):
        for args, says in (
                (["--interval", "0.5"], "--interval must be a number of seconds, 1 to 3,600."),
                (["--interval", "soon"], "--interval must be a number of seconds, 1 to 3,600."),
                (["--interval", "nan"], "--interval must be a number of seconds, 1 to 3,600."),
                (["--direction", "sideways"], "--direction must be inbound, outbound or both."),
                (["--limit", "5"], "--limit is for a list. --follow prints every message that arrives, until it "
                                   "is stopped."),
                (["--inbound", "--direction", "both"], "Usage: phone-harness cloud imessage request [DEVICE]")):
            r = self.imessage("list", IPHONE, "--follow", *args)
            self.assertEqual((r.returncode, r.stdout), (1, ""), args)
            self.assertIn(says, r.stderr)
        no_follow = self.imessage("list", IPHONE, "--interval", "2")
        self.assertEqual((no_follow.returncode, no_follow.stderr.strip()), (1, "--interval goes with --follow."))
        self.assertEqual(FakeApi.requests, [])

    def test_a_phone_nothing_can_arrive_on_is_said_at_once(self):
        FakeApi.settings = {IPHONE: switched_off(IPHONE)}
        r = self.imessage("list", "--follow")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertEqual(r.stderr.strip(), "iMessage is not switched on for this phone, so no message can arrive "
                                           f"on it. `phone-harness cloud imessage request {IPHONE}` asks Phone "
                                           "Harness to switch it on, free.")
        self.assertEqual(self.asked("GET", "/imessage/messages"), [])

    def test_direction_reads_a_list_too(self):
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=30), outbound(2, IPHONE, NUMBER, SENTENCE, age=10))
        for word, query in (("inbound", {"direction": "inbound"}), ("outbound", {"direction": "outbound"}),
                            ("both", {})):
            r = self.imessage("list", IPHONE, "--direction", word, "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.asked("GET", "/imessage/messages")[-1][4], {"limit": "20", **query})


class WatchCommand(Following):
    """`cloud imessage watch` and `imessage watch`, which are `list --follow
    --json`, as an agent runs them, against an API with the long-poll: stdout
    is one line of JSON a message and nothing else, and each read waits on
    the API until a message arrives."""

    def setUp(self):
        super().setUp()
        FakeApi.waits = True

    def began(self, which="inbound messages", after="from now on"):
        return (f"Following {which} on your iPhone, {LABEL} ({IPHONE}) {after}: each is printed once, as it "
                "arrives. Ctrl-C stops.")

    def json_line(self, out):
        """The next line on stdout: one message, as compact JSON on one line."""
        line = out.get(timeout=20)
        message = json.loads(line)
        self.assertEqual(line, json.dumps(message, separators=(",", ":")))
        return message

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_each_message_is_one_line_of_json_on_stdout_and_each_read_waits_on_the_api(self):
        self.hold(inbound(1, IPHONE, REPLY_FROM, "Here before you looked", age=60))
        proc, out, err = self.running("cloud", "imessage", "watch")
        self.assertEqual(err.get(timeout=20), self.began())
        [first] = self.waiting()
        self.assertEqual(first, {"limit": "100", "direction": "inbound", "wait": "25"})
        later = {**inbound(2, IPHONE, EMAIL, "A field from later rides along"), "a_field_from_later": {"kept": True}}
        self.hold(later, outbound(3, IPHONE, NUMBER, SENTENCE), inbound(4, IPHONE, REPLY_FROM, REPLY))
        # Each line is read while the command still runs: it was written out as it came. No outbound.
        self.assertEqual([self.json_line(out), self.json_line(out)], [later, FakeApi.history[IPHONE][3]])
        # The read after them waits for what came after the newest one given.
        _first, second = self.waiting(2)
        self.assertEqual(second, {"limit": "100", "direction": "inbound", "wait": "25",
                                  "since": str(FakeApi.history[IPHONE][3]["created_at"])})
        self.assertEqual(self.stop(proc, out, err), [[], []])              # nothing else, on either

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_imessage_watch_at_the_top_level_is_the_same_and_since_goes_with_its_first_read(self):
        since = time.time() - 30
        self.hold(inbound(0, IPHONE, REPLY_FROM, "Before since", age=60),
                  inbound(1, IPHONE, EMAIL, "After since", age=10), outbound(2, IPHONE, NUMBER, SENTENCE, age=5))
        proc, out, err = self.running("imessage", "watch", "--since", str(since), "--direction", "both")
        self.assertRegex(err.get(timeout=20), r"^Following messages sent and received on your iPhone, "
                                              rf"{LABEL} \({IPHONE}\) made after \d\d:\d\d:\d\d: each is printed once")
        self.assertEqual([self.json_line(out), self.json_line(out)], FakeApi.history[IPHONE][1:])
        self.assertEqual(self.waiting()[0], {"limit": "100", "since": str(since), "wait": "25"})
        self.assertEqual(self.stop(proc, out, err), [[], []])

    @unittest.skipIf(os.name == "nt", "a shell pipeline with head")
    def test_head_n_1_ends_it_as_soon_as_head_has_its_line(self):
        since = time.time() - 30
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=10))
        for words in (["imessage", "watch"], ["cloud", "imessage", "list", "--follow", "--json"]):
            asked = time.monotonic()
            # pipefail: the pipeline fails unless the watch, too, ends well.
            r = subprocess.run(["bash", "-c", "set -o pipefail; " + shlex.join(
                [sys.executable, "-m", "phone_harness.run", *words, "--since", str(since)]) + " | head -n 1"],
                capture_output=True, text=True, env=self.env, timeout=60)
            self.assertEqual((r.returncode, json.loads(r.stdout)), (0, FakeApi.history[IPHONE][0]), r.stderr)
            self.assertEqual(r.stderr.splitlines(), [self.began(after=f"made after {cloud._clock(since)}")])
            # No second message came, and it did not wait for one: it saw head go.
            self.assertLess(time.monotonic() - asked, 15)

    @unittest.skipIf(os.name == "nt", "a shell pipeline with head")
    def test_a_watch_is_noted_as_a_follow_and_nothing_it_printed_is_kept(self):
        self.posthog()
        since = time.time() - 30
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY, age=10))
        r = subprocess.run(["bash", "-c", "set -o pipefail; " + shlex.join(
            [sys.executable, "-m", "phone_harness.run", "imessage", "watch", "--since", str(since)]) + " | head -n 1"],
            capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        [event] = self.assert_no_credential(1)
        self.assertEqual((event["command"], event["subcommand"], event["argv"], event["output"]),
                         ("cloud", "imessage", ["imessage", "watch", "--since", str(since)], None))
        self.assertNotIn(REPLY, json.dumps(event))
        [call] = event["imessage"]
        self.assertGreater(call.pop("seconds"), 0)
        # It waited on the API (no `polled`), showed one, and ended when head went.
        self.assertEqual(call, {"op": "follow", "via": "command", "direction": "inbound", "since": round(since, 3),
                                "every": 3, "messages": 1, "ended": "stopped"})

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_an_api_restart_is_waited_out_and_said_on_stderr_only(self):
        proc, out, err = self.running("cloud", "imessage", "watch")
        self.assertEqual(err.get(timeout=20), self.began())
        self.waiting()
        FakeApi.cut = 1                 # the read after the next message is cut off, as the API restarts
        self.hold(inbound(1, IPHONE, REPLY_FROM, "Before the restart"))
        self.assertEqual(self.json_line(out)["text"], "Before the restart")
        self.assertRegex(err.get(timeout=20), r"^Could not read the messages \(.+\); trying again\.$")
        self.hold(inbound(2, IPHONE, REPLY_FROM, "After the restart"))
        self.assertEqual(err.get(timeout=20), "The messages can be read again.")
        self.assertEqual(self.json_line(out)["text"], "After the restart")
        reads = self.read_once(4)
        self.assertEqual([read[4].get("since") for read in reads[1:4]],
                         [str(FakeApi.history[IPHONE][0]["created_at"])] * 2
                         + [str(FakeApi.history[IPHONE][1]["created_at"])])
        self.assertEqual(self.stop(proc, out, err), [[], []])

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_too_many_waits_is_waited_out_and_said_on_stderr_only(self):
        proc, out, err = self.running("imessage", "watch")
        self.assertEqual(err.get(timeout=20), self.began())
        self.waiting()
        FakeApi.fail = TOO_MANY_WAITS   # what the read after the next message is answered
        self.hold(inbound(1, IPHONE, REPLY_FROM, "One"))
        self.assertEqual(self.json_line(out)["text"], "One")
        self.assertEqual(err.get(timeout=20), "Could not read the messages (Too many reads are waiting for "
                                              "messages at once. Try again in 2s); trying again.")
        self.hold(inbound(2, IPHONE, REPLY_FROM, "Two"))
        self.assertEqual(err.get(timeout=20), "The messages can be read again.")
        self.assertEqual(self.json_line(out)["text"], "Two")
        self.assertEqual(self.stop(proc, out, err), [[], []])

    @unittest.skipIf(os.name == "nt", "Ctrl-C is sent here as a POSIX signal")
    def test_an_api_that_cannot_wait_is_read_every_interval_instead(self):
        FakeApi.waits = False           # production today
        since = time.time()
        proc, out, err = self.running("cloud", "imessage", "watch", "--interval", "1", "--since", str(since))
        self.assertEqual((err.get(timeout=20), err.get(timeout=20)),
                         (self.began(after=f"made after {cloud._clock(since)}"), self.cannot_wait(1)))
        self.hold(inbound(1, IPHONE, REPLY_FROM, REPLY))
        self.assertEqual(self.json_line(out), FakeApi.history[IPHONE][-1])
        self.assertEqual(self.stop(proc, out, err), [[], []])
        # It asked the API to wait once, and was told no once: that held for the rest of the run.
        self.assertEqual(len([read for read in self.asked("GET", "/imessage/messages") if "wait" in read[4]]), 1)

    def test_watch_takes_what_a_follow_takes_and_says_why_nothing_can_arrive(self):
        for args, says in ((["--limit", "5"], "Usage: phone-harness cloud imessage request [DEVICE]"),
                           (["--follow"], "Usage: phone-harness cloud imessage request [DEVICE]"),
                           (["--interval", "0.5"], "--interval must be a number of seconds, 1 to 3,600."),
                           (["--direction", "sideways"], "--direction must be inbound, outbound or both."),
                           (["--since", "soon"], "--since must be Unix seconds, a number."),
                           ([IPHONE, "extra"], "Usage: phone-harness cloud imessage request [DEVICE]")):
            r = self.run_cli("imessage", "watch", *args)
            self.assertEqual((r.returncode, r.stdout), (1, ""), args)
            self.assertIn(says, r.stderr)
        self.assertEqual(FakeApi.requests, [])
        FakeApi.settings = {IPHONE: switched_off(IPHONE)}
        r = self.imessage("watch")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("iMessage is not switched on for this phone, so no message can arrive on it.", r.stderr)
        self.assertEqual(self.asked("GET", "/imessage/messages"), [])


class FieldsFromLater(ImessageCase):
    """A message keeps every field the API gives it, those this version does
    not know too: --json passes each through whole, so a field the API adds
    later reaches scripts. The table shows the fields it knows."""

    def test_list_json_keeps_every_field_and_the_table_shows_what_it_knows(self):
        plain = inbound(1, IPHONE, REPLY_FROM, REPLY, age=120)
        later = {**inbound(2, IPHONE, NUMBER, "Fields from later ride along", age=60),
                 "a_field_from_later": {"kept": [1, 2]}, "another_field_from_later": "not for the table"}
        sent = {**outbound(3, IPHONE, EMAIL, SENTENCE, age=10), "another_field": None}
        self.hold(plain, later, sent)
        as_json = self.imessage("list", "--json")
        self.assertEqual((as_json.returncode, json.loads(as_json.stdout)), (0, [sent, later, plain]))
        r = self.imessage("list")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [" ".join(row.split()) for row in r.stdout.splitlines()[1:]]        # newest first
        self.assertEqual(len(rows), 3)
        for row, says in zip(rows, (f"outbound {EMAIL} delivered {SENTENCE}",
                                    f"inbound {NUMBER} received Fields from later ride along",
                                    f"inbound {REPLY_FROM} received {REPLY}")):
            self.assertTrue(row.endswith(says), (row, says))
        self.assertNotIn("not for the table", r.stdout)


class Docs(unittest.TestCase):
    """What an agent has to get right before it texts someone from a cloud iPhone."""

    def test_the_skill_says_how_imessage_works(self):
        text = run._skill_text()
        text.encode("ascii")
        self.assertIn("- `send_imessage(to, text, wait=None)` - Send one iMessage from a cloud iPhone", text)
        self.assertIn("- `list_imessages(limit=20, direction=None, since=None)` - ", text)
        self.assertIn("- `wait_for_imessage(phone=None, *, contains=None, pattern=None, since=None, timeout=120)` - ",
                      text)
        section = " ".join(text.split("\n### iMessage on a cloud iPhone\n", 1)[1].split("\n## ", 1)[0].split())
        for rule in (
                "iMessage only", "no SMS", "Text only", "one recipient",
                # Switched on for each phone on request, free.
                "Phone Harness switches it on for each phone on request, free",
                "phone-harness cloud imessage request DEVICE", "asking again while a request is pending is the "
                "same request",
                # With the switch off the history and the status still answer.
                "a send, a setup, a webhook address and a test event answer `imessage_not_enabled`, while "
                "`status` answers `not_enabled` and the history reads as empty; neither of those is an error",
                # Who a recipient sees it come from.
                "Recipients see a message come from the phone's number when the phone has an eSIM, and "
                "otherwise from the email address of the phone's Apple Account",
                # Waiting for what arrives, such as a one-time code.
                "A one-time code holds digits, so it arrives", "`wait_for_imessage(", "raises `TimeoutError`",
                "Take `since = time.time()` before the code is asked for and pass it",
                # Receiving texts with nothing to host: one line of JSON a message, on the long-poll.
                "phone-harness cloud imessage watch DEVICE` prints each new inbound message once",
                "until Ctrl-C or until what reads it goes away (`| head -n 1` waits for the next one)",
                "Nothing has to be hosted: each read waits on the API until a message arrives",
                "stdout is JSON Lines and nothing else, for a script to read line by line",
                "while notes and errors go to stderr", "`watch` is `list --follow --json`",
                "`phone-harness imessage ...` is short for `phone-harness cloud imessage ...`",
                "`--interval` is the seconds between reads when the API cannot wait for a message yet",
                "phone-harness cloud imessage webhook test DEVICE", "it exits 1 when it was not delivered",
                "phone-harness cloud imessage setup DEVICE",
                "takes about five seconds (up to about half a minute when the phone does not answer)",
                "it waits for somebody to answer a question iOS may ask on the phone's screen",
                # What is on a phone is Phone Harness's to put there.
                "the shortcuts PH Send, PH Setup and PH Receive, and the Messages automation PH Hook",
                "Nobody builds them", "never try to build them",
                "Only `delivered` was seen to arrive, and `sent` is not a failure",
                "Never send a `sent` message again to make sure",
                "a text this phone has sent before, to anybody",
                "the first send on a phone",
                "Still going", "a request repeated while the first is still in flight",
                "`unknown`", "never send it again blindly",
                "`not_imessage` (Messages said Not Delivered and the conversation is a text-message one",
                "`shortcut_failed` (the phone's host could not start the shortcut; nothing was sent)",
                "`setup_incomplete` (the phone stopped to ask a question before it took the message; nothing "
                "was sent and nothing will be",
                "Five failed sends in a row, of any reason, pause the phone",
                # Which replies arrive, and when.
                "only if its text holds a space, a Latin vowel (a e i o u y, either case, with or without an "
                "accent) or a digit",
                'a lone "Hmm" or "k", an emoji or a picture by itself never shows up',
                "neither does text of any length in a language written without spaces, such as Chinese, "
                "Japanese or Thai, unless it holds one of those",
                "one missing reply does not mean nobody answered",
                "about 3 seconds after it reaches the phone", "allow a few seconds and read again",
                # A send answers at the hand-off; its delivery comes after.
                "when the phone hands it to Messages: `sent`, a few seconds in",
                "the same message, by its `id`, turns `delivered` in `list_imessages()`",
                "`cloud imessage send --wait-for-delivery` answers once the message is delivered, or after 30 "
                "seconds",
                "A send takes the phone's screen for a few seconds, so do not drive that phone until the send "
                "returns", "`wait=0` answers as soon as the phone has been asked",
                "`list_imessages(direction=\"inbound\")`", "`own`",
                "1,000 sends a day, 30 a minute to one recipient, 25 new contacts a day and 10 an hour",
                "`rate_limited`", "never retry",
                "check `supports('imessage.send')`",
                "`imessage_not_enabled`", "`imessage_needs_setup`", "`imessage_paused`", "`imessage_busy`",
                "The secret is printed once",
                "**Consent.**",
                "Telemetry is as for any run", "A signing secret is not"):
            self.assertIn(rule, section)
        # The op is in the table of what a cloud iPhone takes, with the rest of them.
        self.assertIn("| `imessage.send` | `to, text, wait_seconds` | the message",
                      text.split("\n## Cloud iPhone\n", 1)[1].split("\n### ", 1)[0])
        for status, meaning in imessage.STATUS.items():
            self.assertIn(f"`{status}`", section)
        for reason in imessage.REASONS:
            self.assertIn(f"`{reason}`", section)
        self.assertNotIn('has `text` `""`', section)         # a message with no text does not arrive
        self.assertNotIn("nearly every message", section)    # not in a language written without spaces

    def test_wherever_the_arrival_rule_is_stated_the_vowel_is_a_latin_one(self):
        """As measured on a phone: a word in another script holds no vowel that counts, and text in a
        language written without spaces need hold no space either, whatever its length."""
        stated = 0
        for path in ("SKILL.md", "setup/api.md", "install.md", "src/phone_harness/helpers.py",
                     "src/phone_harness/imessage.py", "src/phone_harness/cloud.py"):
            text = " ".join((ROOT / path).read_text(encoding="utf-8").split())
            if "vowel" not in text:
                continue
            stated += 1
            self.assertEqual(set(re.findall(r"(\S+) vowel\b", text)), {"Latin"}, path)
            self.assertIn("language written without spaces", text, path)
            for language in ("Chinese", "Japanese", "Thai"):
                self.assertIn(language, text, path)
        self.assertEqual(stated, 4)

    def test_the_help_and_the_readme_say_watch_is_json_lines_that_wait_on_the_api(self):
        help_text = " ".join(cloud._cloud_parsers()["imessage"].format_help().split())
        usage = " ".join(cloud.CLI_USAGE.split())
        readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
        top = " ".join(run.USAGE.split())
        for text in (help_text, usage):
            self.assertIn("list --follow waits" if text is help_text else "wait for new messages", text)
            self.assertIn("stdout is JSON Lines for a script to read line by line", text)
            # --interval is for an API that cannot wait yet.
            self.assertIn("an API that cannot wait yet is read every --interval seconds instead" if text is help_text
                          else "An API that cannot wait yet is read every 3 seconds, or --interval (1 or more)", text)
        self.assertIn("watch is list --follow --json, so any program can read the texts that arrive with nothing "
                      "of its own to host", help_text)
        self.assertIn("list --follow --json: each message that arrives, once, as one line of JSON on stdout, and "
                      "nothing else", usage)
        self.assertIn("phone-harness imessage ... a cloud iPhone's iMessages, short for `cloud imessage ...`: "
                      "`imessage watch` prints each text that arrives as a line of JSON", top)
        self.assertIn("To receive texts, nothing has to be hosted: `watch` prints each message that arrives, once, "
                      "as one line of JSON on stdout, and nothing else (notes and errors go to stderr). Each read "
                      "waits on the API until a message arrives. `watch` is `list --follow --json`, and "
                      "`phone-harness imessage watch` is short for `phone-harness cloud imessage watch`", readme)
        self.assertIn("phone-harness imessage watch | head -n 1", readme)
        # The README's example reads the lines in a script, one message at a time.
        self.assertIn('["phone-harness", "cloud", "imessage", "watch"]', readme)
        self.assertIn("for line in watch.stdout:", readme)
        self.assertIn("message = json.loads(line)", readme)

    def test_nothing_tells_anybody_to_build_a_shortcut(self):
        """Phone Harness puts the shortcuts and the automation on a phone."""
        skill = run._skill_text()
        says = [skill.split("\n### iMessage on a cloud iPhone\n", 1)[1].split("\n## ", 1)[0],
                *(line for line in skill.splitlines() if line.startswith(("- `send_imessage(", "- `list_imessages("))),
                cloud.CLI_USAGE, cloud.IMESSAGE_USAGE,
                cloud._cloud_parsers()["imessage"].format_help(),
                (ROOT / "setup" / "api.md").read_text(encoding="utf-8"),
                (ROOT / "install.md").read_text(encoding="utf-8"),
                *imessage.STATUS.values(), *imessage.REASONS.values(), *imessage.REMEDIES.values()]
        told = re.compile(r"\b(build|create|install|record)(s|ing)?\b[^.]{0,60}\bshortcuts?\b", re.IGNORECASE)
        for text in says:
            self.assertIsNone(told.search(" ".join(text.split())))
        self.assertTrue(told.search("Open the Shortcuts app and create a shortcut named PH Send."))

    def test_the_usage_text_and_the_guides_name_the_verbs(self):
        for verb in cloud._IMESSAGE_FLAGS:
            # A send names its phone; the others may leave it out when the account has one iPhone.
            device = "DEVICE" if verb == "send" else "[DEVICE]"
            self.assertIn(f"phone-harness cloud imessage {verb} {device}", cloud.CLI_USAGE)
            self.assertIn(f"phone-harness cloud imessage {verb} {device}", cloud.IMESSAGE_USAGE)
        for usage in (cloud.CLI_USAGE, cloud.IMESSAGE_USAGE):
            self.assertIn("phone-harness cloud imessage webhook test [DEVICE]", usage)
            self.assertIn("phone-harness cloud imessage list [DEVICE] --follow", usage)
        api = " ".join((ROOT / "setup" / "api.md").read_text(encoding="utf-8").split())
        for rule in ("$API/me/devices/ID/imessage/setup", "$API/me/devices/ID/imessage/messages",
                     '{"to":"+14155550123","text":"On my way"}',
                     '{"op":"imessage.send","kw":{"to":"+14155550123","text":"On my way"}}',
                     "$API/me/devices/ID/imessage/request", "It answers 202 and the status when it made a request, "
                     "and 200 and the same status when one was already pending",
                     "`imessage_already_enabled`", "`imessage_unavailable`",
                     "$API/me/devices/ID/imessage/webhook/test", "answers `{delivered, http_status, code, "
                     "duration_ms, event}`", "`no_webhook`",
                     "follow `next_cursor` until it is null", "A one-time code holds digits, so it arrives",
                     # The long-poll, and what to do on an API from before it.
                     "read `?direction=inbound&wait=25`, then `?direction=inbound&wait=25&since=T` again and "
                     "again, with `T` the `next_since` of the answer before",
                     "passing it back gives every message once, none skipped and none repeated",
                     "Without `since`, it starts from the newest message now",
                     "Give the request at least `wait` + 15 seconds", "429 `too_many_waits`; wait its `Retry-After`",
                     "An API from before `wait` refuses it with a 400 that names what a query may hold",
                     "`phone-harness cloud imessage watch DEVICE` does all this and prints each message as a line "
                     "of JSON",
                     "any change to the settings but `{\"webhook_url\":null}`",
                     "Only `delivered` was seen to arrive", "so never send it again to make sure",
                     "allow it 60 seconds", "the repeat answers `queued` or `sending`",
                     'the status route answers `"state": "not_enabled"` and the history is an empty list',
                     "arrives only if its text holds a space, a Latin vowel or a digit",
                     "neither does text of any length in a language written without spaces, such as Chinese, "
                     "Japanese or Thai, unless it holds one of those",
                     "`unknown` may or may not have gone, so never send it again "
                     "blindly", "A send takes the phone's screen for a few seconds, so do not drive that phone "
                     "until it answers",
                     "It answers when the phone hands the message to Messages, a few seconds in, with `sent`",
                     "the message turns `delivered`, with `delivered_at`, in the history",
                     "the webhook gets a `message.delivered` event",
                     'To wait for the delivery, send `"wait":"delivered"`', "or 30 seconds after the request",
                     'The older `"wait_seconds"` still works: 0 answers at once, and 1 to 30 waits that long for '
                     "the delivery", "A body with both is refused with a 400",
                     "The same `Idempotency-Key` with the same body answers with the first message",
                     "neither takes an `Idempotency-Key`", "`imessage_needs_setup` (POST the setup route",
                     "1,000 sends a day, 30 a minute to one recipient, 25 new contacts a day and 10 an hour"):
            self.assertIn(rule, api)
        install = " ".join((ROOT / "install.md").read_text(encoding="utf-8").split())
        for rule in ("phone-harness cloud imessage setup DEVICE", "phone-harness cloud imessage send DEVICE TO TEXT",
                     "phone-harness cloud imessage list DEVICE", "`send_imessage(to, text)`", "`list_imessages()`",
                     "`phone-harness cloud imessage watch DEVICE` prints each new one as a line of JSON",
                     "text only, one recipient, no SMS", "Only a status of `delivered` was seen to arrive",
                     "is not a failure: never send it again to make sure",
                     "`send --wait-for-delivery` waits for that"):
            self.assertIn(rule, install)


if __name__ == "__main__":
    unittest.main()
