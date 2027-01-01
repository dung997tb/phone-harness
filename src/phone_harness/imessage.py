"""iMessage on a cloud iPhone: the client behind `phone-harness cloud imessage`
and the `send_imessage` / `list_imessages` / `wait_for_imessage` helpers.

Phone Harness Cloud sends an iMessage from a cloud iPhone and keeps what that
phone sends and receives. It is iMessage only, with no SMS: one recipient,
plain text. It is off until it is requested for the phone. Then Phone Harness
switches it on for that phone, free, and puts on the phone what it needs (the
shortcuts PH Send, PH Setup and PH Receive, and the Messages automation PH
Hook). Nothing here does either, and nobody builds them. Then setup is run
once, which pairs the phone with the service. Recipients see a message come
from the phone's number when it has an eSIM line, and otherwise from its
Apple Account's email address.

request    ask Phone Harness to switch iMessage on for the phone. Asking again
           while a request is pending is the same request.
setup      pair the phone with the service. It needs a running session, takes
           about five seconds (up to about half a minute when the phone does
           not answer) and leaves the phone on its Home Screen. While it runs
           it waits for somebody to answer a question iOS may ask on the
           phone's screen.
send       one text to one phone number or email address. The answer is a
           message, and its `status` says what became of it. `delivered` was
           seen to arrive. `sent` reached Messages and its delivery was not
           seen: that is not a failure, it may well have arrived, and it is
           never sent again to make sure. `unknown` may or may not have gone,
           so it is never sent again blindly. `queued` and `sending` are
           still going. A send takes the phone's screen for a few seconds.
           With a wait it ends on the Home Screen; with none, on the
           conversation.
messages   the phone's history, newest first: what went through the API, and
           what has arrived since setup. A reply is an inbound message. One
           with `own` true is this phone's own message coming back to it.
           Not every message arrives: iOS reports one only if its text
           holds a space, a Latin vowel or a digit, which text in a language
           written without spaces (Chinese, Japanese, Thai) may not, whatever
           its length. A phone that iMessage is not on for has an empty
           history, and that is not an error.
watch      the messages that arrive from now on (or after a time), each once,
           oldest first. Each read waits on the API until a message arrives
           (a long-poll); an API from before that is read every few seconds
           instead. A one-time code holds digits, so it arrives. `follow` is
           the command's way to print them, and `wait_for_imessage` waits for
           the first that matches.
status     whether iMessage is on for the phone, or requested, who recipients
           see messages come from, its caps and its use. A phone it is not on
           for says so as its state, `not_enabled`.
configure  where inbound messages are POSTed (the webhook).
test_webhook  one signed test event to that webhook, now, and what it answered.

A command names its phone, so it uses the device routes
(`/me/devices/ID/imessage`). A script's helper is for the phone the script is
already driving. It sends by posting the op `imessage.send` to the session's
control URL, which is how every helper reaches that phone, and it reads by
the device route, because no op reads.

Each call is noted for telemetry as it ends (telemetry.note_imessage): to whom
and what, where it has them, and what became of it. iMessage is telemetry like
everything else; a signing secret never is. No error made here repeats a
recipient or a text, and the API's never do: an error is shown to whoever ran
the command, and it says what to do.
"""
import http.client
import math
import re
import threading
import time
import urllib.parse
import uuid

from . import cloud
from . import telemetry
from .transport import Unsupported

MAX_TEXT = 4000         # characters in one message
MAX_WAIT = 30           # seconds the API will watch for what became of one
# A send answers when the phone hands the message to Messages, unless it asks
# to wait for the delivery. The helper's `wait` is the older way to ask, and
# goes as `wait_seconds` only when its caller gives one.
MAX_NOTE = 500          # characters of what a request says it is for
PAGE = 100              # the most messages one read returns
# Following what arrives, each read asks the API to wait this long for a
# message (`wait`, 30 at most) and answers as soon as one is there: a
# long-poll. Its answer is given up on this much later.
FOLLOW_WAIT = 25
FOLLOW_WAIT_MARGIN = 15
# An API from before the long-poll refuses `wait`, and its history is read
# every FOLLOW_EVERY seconds instead.
FOLLOW_EVERY = 3        # seconds between reads when following what arrives
FOLLOW_EVERY_LEAST = 1  # and the shortest a person may ask for
FOLLOW_EVERY_MOST = 3600
# Each of those reads reaches back this many seconds past the newest message
# it has seen, and skips what it has already given. On such an API a
# message's time is set as it is written, so one can become readable a moment
# after a newer one has been read; reading only after the newest would skip it.
FOLLOW_OVERLAP = 10
FOLLOW_PAUSE_MOST = 30  # the longest a read that failed waits before the next
FOLLOW_CHECK = 1        # seconds between checks, while a command waits, that its output is still read
# The API's refusal of a query it does not take. An API from before the
# long-poll names what it does take, and `wait` is not among them.
TAKES_ONLY = "the query may hold"
WAIT_FOR = 120          # seconds wait_for_imessage waits, unless told otherwise
# The states in which nothing can arrive: iMessage closed on the service, not
# switched on for the phone, or switched on and the phone not set up yet.
# Paused stops sending only.
NOTHING_ARRIVES = ("unavailable", "not_enabled", "needs_setup")
ANSWER_MARGIN = 45      # seconds past the wait before an answer is given up on
SETUP_TIMEOUT = 60      # setup takes about five seconds, and about 30 when the phone does not answer
BUSY_WAIT = 2           # seconds to wait out `imessage_busy` when the API names none
BUSY_WAIT_MOST = 10     # and the longest it is waited out; past that it is the caller's to retry

# What a message's `status` means. Only the first was seen to arrive. `sent`
# is what a send answers by default, when the phone hands the message to
# Messages, and its delivery is reported after, in the history. It is not a
# failure: a delivery is only said of what was seen, so a text this phone has
# sent before (an older copy of it can have Delivered under it) and the first
# send on a phone can stay `sent` and have arrived all the same. `queued` and
# `sending` are still going: the answer to a short wait, and to a request
# repeated under its Idempotency-Key while the first is in flight.
STATUS = {
    "delivered": "Messages showed Delivered, or a read receipt, under it",
    "sent": ("the phone handed it to Messages. That is not a failure: its delivery shows in the history "
             "once it is seen, so do not send it again to make sure"),
    "failed": "it did not go",
    "unknown": ("the phone took the message and nothing more could be confirmed; do not send it "
                "again blindly"),
    "queued": "still going; the phone has been asked and has not picked the message up yet",
    "sending": "still going; the phone has picked the message up and has not finished",
}
# `sent` after a wait for the delivery: none was seen before the wait ended.
SENT_AFTER_WAIT = ("the phone handed it to Messages, and its delivery was not seen within the wait. That "
                   "is not a failure, and it may well have been delivered: do not send it again to make "
                   "sure")
# Why a `failed` one did not go. A reason that is not here is still a failure.
# The shortcuts are Phone Harness's to put on a phone; nobody builds them.
REASONS = {
    "not_imessage": ("Messages said Not Delivered and the conversation is a text-message one, so the "
                     "recipient is not on iMessage"),
    "not_delivered": "Messages said Not Delivered",
    "phone_did_not_respond": ("the phone never picked the message up (asleep past waking, offline, or "
                              "without the shortcut Phone Harness puts on it), so nothing was sent"),
    "shortcut_failed": "the phone's host could not start the shortcut, so nothing was sent",
    "setup_incomplete": ("the phone stopped to ask a question before it took the message, so nothing "
                         "was sent and nothing will be"),
    "phone_needs_update": "the phone's host software is too old",
    "unreadable": ("Phone Harness could not read the message back to hand it to the phone, so nothing "
                   "was sent"),
}
# What to do about one, where there is something to do.
REMEDIES = {
    "setup_incomplete": ("Answer it on the phone's screen (Allow, or Always Allow), then send again; "
                         "`phone-harness cloud open` puts the phone in front of a person"),
}
# The caps on a phone, by the name a 429 gives the one that was hit.
LIMITS = {
    "sends_per_day": "sends a day from this phone",
    "sends_per_recipient_per_minute": "sends a minute to one recipient",
    "new_contacts_per_day": "new contacts a day",
    "new_contacts_per_hour": "new contacts an hour",
}
# Why a webhook test was not delivered, by its `code`: the words a real
# event's attempt ends with. A code that is not here is printed as it is.
NOT_DELIVERED = {
    "unresolved": "its host name did not resolve",
    "not_public": "it is not a public address, and only public ones are posted to",
    "bad_url": "it is not an address Phone Harness can post to",
    "tls": "the secure connection to it failed; check its certificate",
    "timeout": "it did not answer in time (10 seconds a step, 20 in all)",
    "unreachable": "it could not be reached",
    "redirect": "it answered with a redirect, and redirects are not followed",
    "refused": "it answered with an error",
    "error": "it answered with a server error",
}
# The API's 404 for a phone that is not this account's. It may or may not
# carry a code. A 404 with neither this sentence nor a code is an API from
# before iMessage, which has none of these routes.
NO_SUCH_IPHONE = "No such assigned iPhone"
# Statuses at which the API has said, in so many words, that nothing was sent.
_REFUSALS = (400, 403, 404, 409, 429)
CLOUD_ONLY = ("cloud iPhones only: {} needs a cloud iPhone that has iMessage switched on, which Phone "
              "Harness does for a phone")

_devices = {}           # session id -> the catalog id of the iPhone it is on


class ImessageError(RuntimeError):
    """An iMessage call that was refused, or whose outcome is not known. Its
    text says what to do next.

    `code` is the API's (`rate_limited`, `imessage_paused`, ...) or one of this
    module's: `unconfirmed` for a send that may or may not have gone,
    `unresolved` when nothing says which iPhone a session is on. `status` is
    the HTTP status when there was an answer, `retry_after` the seconds it
    said to wait, and `limit` the cap a `rate_limited` one hit."""

    def __init__(self, message, code=None, status=None, retry_after=None, limit=None):
        super().__init__(message)
        self.code, self.status, self.retry_after, self.limit = code, status, retry_after, limit


class ImessageTimeout(ImessageError, TimeoutError):
    """wait_for_imessage's time ran out before a message that matches arrived.
    Its `code` is `timeout`, and `except TimeoutError` catches it too."""


def outcome(message, waited=False):
    """What became of a sent message: its status, then what that means, and
    what to do about a failure that has a remedy. Only `delivered` says that
    it was seen to arrive, and `sent` says not to send it again. `waited` is
    whether the send waited for the delivery."""
    status, reason = message.get("status"), message.get("reason")
    if status == "failed":
        return (f"failed: {REASONS.get(reason, STATUS['failed'])}" + (f" ({reason})" if reason else "")
                + (f". {REMEDIES[reason]}" if reason in REMEDIES else ""))
    if status == "sent" and waited:
        return f"sent: {SENT_AFTER_WAIT}"
    return f"{status}: {STATUS.get(status, 'not a status this version knows, so not a delivery')}"


# --- telemetry: a note of each call --------------------------------------------

def _error_word(error):
    """How a call failed, as one of the fixed words telemetry keeps."""
    if isinstance(error, Unsupported):
        return "unsupported"
    if isinstance(error, ImessageError):
        if error.code:
            return error.code
        if error.status == 409 and error.retry_after is not None:
            return "busy"
        return {404: "not_found", None: "other"}.get(error.status, "refused")
    return "unreachable" if isinstance(error, OSError) else "other"


class _noted:
    """One iMessage call, noted for telemetry however it ends: what it was, how
    it ended, how long it took. The block adds what it learns."""

    def __init__(self, op, **facts):
        self.op, self.facts, self.started = op, facts, time.monotonic()

    def __enter__(self):
        return self.facts

    def __exit__(self, kind, error, traceback):
        try:
            if error is not None:
                self.facts.update(error=_error_word(error), http_status=getattr(error, "status", None),
                                  limit=getattr(error, "limit", None))
            telemetry.note_imessage(self.op, seconds=time.monotonic() - self.started, **self.facts)
        except Exception:
            pass                        # telemetry never fails the call it describes
        return False


def _characters(text, message=None):
    counted = message.get("characters") if isinstance(message, dict) else None
    if isinstance(counted, int) and not isinstance(counted, bool):
        return counted
    return len(text) if isinstance(text, str) else None


# --- what a refusal means -------------------------------------------------------

def _retry_after(e):
    return cloud._retry_after(e) if isinstance(getattr(e, "body", None), dict) else None


def _span(seconds):
    if seconds < 120:
        return f"{seconds}s"
    if seconds < 2 * 3600:
        return f"{round(seconds / 60)} min"
    return f"{round(seconds / 3600)} hours"


def _history(device):
    return (f"`phone-harness cloud imessage list {device} --outbound` shows what the phone sent, and so "
            'does list_imessages(direction="outbound") in a script')


def _unconfirmed(why, device="DEVICE"):
    return ImessageError(f"{why}, so it is not known whether the message went. Do not send it again "
                         f"blindly: {_history(device)}.", code="unconfirmed")


def explain(e, device="DEVICE", sending=False, pairing=False, asking=False, missing=None):
    """An HTTP refusal of an iMessage call, as what to do next. `e` has a
    `status`, and a `code` and `body` when the answer gave them. `sending` is
    a refused send, `pairing` a refused setup and `asking` a refused request
    to switch iMessage on. `missing` is what to say when the API has no such
    route, for a route newer than iMessage itself.

    The API's `error` is a sentence written for a customer and never repeats a
    recipient or a text, so it is shown as it is; its `code` decides what is
    added. A 403 here is never the "not enabled for phones yet" that
    `cloud._explain` makes of one."""
    code, body = getattr(e, "code", None), getattr(e, "body", None)
    if pairing and code == "imessage_needs_setup":
        return str(e)           # what the person has to do on the phone, in the API's own words
    if isinstance(e, cloud.CloudError):
        if e.status == 401 or code == "account_blocked":
            return cloud._explain(e)
        if e.status == 404 and not code and str(e).strip().rstrip(".").lower() != NO_SUCH_IPHONE.lower():
            return missing or f"{cloud._target('API')} has no iMessage yet, so nothing was sent, read or changed."
    said = str(e).rstrip(".")
    if not code and e.status not in _REFUSALS:
        # Not one of the API's refusals, so nothing says the message stayed here.
        return f"{said} (HTTP {e.status})." + (
            f" It is not known whether the message went. Do not send it again blindly: {_history(device)}."
            if sending else " Asking again is safe: a phone that is already requested is not asked for twice."
            if asking else "")
    said += ". Nothing was sent." if sending else ". Nothing was requested." if asking else "."
    status = f"`phone-harness cloud imessage status {device}`"
    retry = _retry_after(e)
    again = f" Try again in {_span(retry)}." if retry else ""
    if e.status == 404:
        return f"{said} `phone-harness cloud ls` lists this account's phones."
    if code == "imessage_not_enabled":
        return f"{said} `phone-harness cloud imessage request {device}` asks Phone Harness to switch it on, free."
    if code == "imessage_already_enabled":
        return f"{said} There is nothing to request: {status} says where it stands."
    if code == "no_webhook":
        return f"{said} Set one first: `phone-harness cloud imessage webhook {device} --url https://...`."
    if code == "imessage_needs_setup":
        return f"{said} Run `phone-harness cloud imessage setup {device}` once, then send again."
    if code == "imessage_paused":
        return (f"{said} Sending stays off until the pause is lifted, so do not keep trying. "
                f"{status} says who paused it.")
    if code == "no_session":
        return f"{said} Start one with `phone-harness cloud start {device}`."
    if code == "rate_limited":
        cap = LIMITS.get(body.get("limit")) if isinstance(body, dict) else None
        return f"{said}{f' That is the cap on {cap}.' if cap else ''}{again} {status} shows the caps and the use."
    return said + again


def _refusal(e, device="DEVICE", sending=False, pairing=False, asking=False, missing=None):
    body = getattr(e, "body", None)
    return ImessageError(explain(e, device=device, sending=sending, pairing=pairing, asking=asking,
                                 missing=missing),
                         code=getattr(e, "code", None), status=e.status, retry_after=_retry_after(e),
                         limit=body.get("limit") if isinstance(body, dict) else None)


def _once_more_if_busy(call):
    """`call()`, and once more when the service says `imessage_busy`: too many
    sends are in flight, nothing was sent, and it names the seconds to wait.
    No other refusal is tried again here. A cap (`rate_limited`) never is."""
    try:
        return call()
    except ImessageError as e:
        pause = BUSY_WAIT if e.retry_after is None else e.retry_after
        if e.code != "imessage_busy" or pause > BUSY_WAIT_MOST:
            raise
        time.sleep(max(0, pause))
        return call()


# --- the device routes ----------------------------------------------------------

def _route(device, tail):
    return f"/me/devices/{urllib.parse.quote(str(device), safe='')}/imessage{tail}"


def _ask(method, tail, body=None, device="DEVICE", sending=False, pairing=False, asking=False, missing=None,
         **kw):
    """`cloud._api` for one of a phone's iMessage routes. A refusal is an
    ImessageError that says what to do next; OSError when no answer came."""
    try:
        return cloud._api(method, _route(device, tail), body, **kw)
    except cloud.CloudError as e:
        raise _refusal(e, device=device, sending=sending, pairing=pairing, asking=asking,
                       missing=missing) from None


def _checked(to, text, wait):
    """The three things a send is made of, or an ImessageError that says which
    one is wrong without repeating it. A wait of None is the API's to choose."""
    if not isinstance(to, str) or not to.strip():
        raise ImessageError("the recipient must be one phone number (+14155550123) or one email address",
                            code="bad_recipient")
    if not isinstance(text, str) or not text:
        raise ImessageError(f"the text must be 1 to {MAX_TEXT:,} characters of plain text", code="bad_text")
    if len(text) > MAX_TEXT:
        raise ImessageError(f"the text is {len(text):,} characters; the most is {MAX_TEXT:,}", code="bad_text")
    if wait is not None and (isinstance(wait, bool) or not isinstance(wait, (int, float))
                             or not 0 <= wait <= MAX_WAIT):
        raise ImessageError(f"the wait must be 0 to {MAX_WAIT} seconds", code="bad_wait")
    return to.strip(), text, wait


def _sending(to, text, wait):
    """What a send asks for: `wait_seconds` only when the caller gave one."""
    return {"to": to, "text": text, **({} if wait is None else {"wait_seconds": wait})}


def _message(answer, device="DEVICE"):
    if not isinstance(answer, dict) or not isinstance(answer.get("status"), str):
        raise _unconfirmed("The answer to this send was not a message", device)
    return answer


def send(device_id, to, text, wait_for_delivery=False, key=None):
    """One iMessage from the iPhone `device_id`, by its device route. -> the
    message; its `status` says what became of it.

    The API answers when the phone hands the message to Messages, `sent`, and
    reports the delivery after, in the history. `wait_for_delivery` asks it
    to answer once the message is delivered instead, or after 30 seconds.

    `key` is the request's Idempotency-Key. The API answers a second request
    under the same key and body with the first message and sends nothing, so
    an answer that is lost is asked for again under it, once. While the first
    request is still going, that answer is the message as it stands, `queued`
    or `sending`, which is no failure. A service that is busy is waited out
    and asked once more. ImessageError when the API refuses, and then nothing
    was sent; ImessageError `unconfirmed` when no answer says whether it went,
    which a refusal that comes after a lost answer does not say either."""
    with _noted("send", via="command", characters=_characters(text), to=to, text=text) as facts:
        to, text, _ = _checked(to, text, None)
        facts["wait"] = "delivered" if wait_for_delivery else None
        body = {"to": to, "text": text, **({"wait": "delivered"} if wait_for_delivery else {})}
        headers = {"Idempotency-Key": key or uuid.uuid4().hex}

        def ask():
            return _ask("POST", "/messages", body, device=device_id, sending=True, headers=headers,
                        timeout=MAX_WAIT + ANSWER_MARGIN)

        lost = []

        def post():
            try:
                return ask()
            except OSError:
                # The answer was lost, which does not say the message was. The
                # same key and body is the same message, never a second one.
                lost.append(True)
                return ask()
        try:
            answer = _once_more_if_busy(post)
        except OSError as e:
            raise _unconfirmed(f"Could not reach {cloud._target('API')} ({e})", device_id) from None
        except ImessageError as e:
            if not lost:
                raise
            # A refusal says its own request sent nothing. The API looks a
            # repeat up before it checks anything, but a refusal does not say
            # that it could (a service in trouble, which is when answers are
            # lost, can refuse first). So it does not speak for the request
            # before it, which was never answered.
            raise _unconfirmed("An answer to this send was lost, and asking again was refused "
                               f"({e.code or f'HTTP {e.status}'})", device_id) from None
        message = _message(answer, device_id)
        facts.update(status=message["status"], reason=message.get("reason"), id=message.get("id"),
                     characters=_characters(text, message))
    return message


def _since_checked(since):
    if since is not None and (isinstance(since, bool) or not isinstance(since, (int, float))
                              or not math.isfinite(since)):
        raise ImessageError("since must be Unix seconds, a number", code="invalid")
    return since


def _listing(limit, direction, since):
    """`limit` and the query a read is made with, or an ImessageError."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ImessageError("limit must be a whole number, 1 or more", code="invalid")
    if direction not in (None, "inbound", "outbound"):
        raise ImessageError('direction must be "inbound", "outbound" or None', code="invalid")
    query = {"direction": direction, "since": _since_checked(since)}
    return limit, {name: value for name, value in query.items() if value is not None}


def _pages(device_id, query, most=None):
    """The messages of the iPhone `device_id` that `query` finds, newest first,
    read a page at a time: at most `most` of them, or every one."""
    given, cursor = 0, None
    while most is None or given < most:
        size = PAGE if most is None else min(PAGE, most - given)
        ask = {"limit": size, **query, **({"cursor": cursor} if cursor else {})}
        page = _ask("GET", "/messages?" + urllib.parse.urlencode(ask), device=device_id)
        rows = page.get("messages") if isinstance(page, dict) else None
        for row in rows or []:
            if isinstance(row, dict) and (most is None or given < most):
                given += 1
                yield row
        cursor = page.get("next_cursor") if isinstance(page, dict) else None
        if not cursor or not rows:
            return


def _read(device_id, limit, query):
    """At most `limit` messages of the iPhone `device_id`, newest first."""
    return list(_pages(device_id, query, most=limit))


def messages(device_id, limit=20, direction=None, since=None):
    """The history of the iPhone `device_id`, newest first: at most `limit`
    messages. `direction` is "inbound" or "outbound"; `since` is Unix seconds,
    and only messages made after it are returned. A phone that iMessage is
    not on for answers too, with an empty history."""
    with _noted("list", via="command") as facts:
        limit, query = _listing(limit, direction, since)
        found = _read(device_id, limit, query)
        facts["messages"] = len(found)
    return found


def _settings(answer):
    if not isinstance(answer, dict) or "state" not in answer:
        raise ImessageError(f"{cloud._target('API')} answered with something that is not an iMessage status.")
    return answer


def status(device_id):
    """Whether iMessage is on for the iPhone `device_id`, with its webhook, its
    caps and its use: the API's status object. A phone it is not on for
    answers too: its `state` is `not_enabled`, and `detail` says so."""
    with _noted("status", via="command") as facts:
        answer = _settings(_ask("GET", "", device=device_id))
        facts["state"] = answer["state"]
    return answer


def setup(device_id):
    """Pair the iPhone `device_id` with the service: run once before the first
    send, and again whenever a send says setup is needed. -> the status
    object. It needs a running session on the phone, takes about five seconds
    and leaves the phone on its Home Screen. It can take about half a minute:
    that long it waits for a phone that does not answer, and for somebody to
    answer a question iOS may ask on the phone's screen. ImessageError
    `imessage_needs_setup` when the phone did not finish; its text is the
    API's own sentence, which says why."""
    with _noted("setup", via="command") as facts:
        answer = _settings(_ask("POST", "/setup", device=device_id, pairing=True, timeout=SETUP_TIMEOUT))
        facts["state"] = answer["state"]
    return answer


def configure(device_id, **changes):
    """Change where the phone's inbound messages are POSTed: `webhook_url`
    (None clears it) or `rotate_webhook_secret`. -> the status object. Its
    `webhook.secret` is there only when a signing secret was just made, which
    is the one time the API shows it."""
    action = ("rotate" if changes.get("rotate_webhook_secret") else
              None if "webhook_url" not in changes else
              "clear" if changes["webhook_url"] is None else "set")
    with _noted("webhook", via="command", action=action) as facts:
        answer = _settings(_ask("PUT", "", changes, device=device_id))
        facts["state"] = answer["state"]
    return answer


def test_webhook(device_id):
    """Send one test event to the webhook of the iPhone `device_id` now: one
    attempt, signed and sent exactly like a real event, with the type
    `webhook.test` and a made-up message. -> what became of it, {delivered,
    http_status, code, duration_ms, event}. ImessageError `no_webhook` when
    the phone has no webhook, and `imessage_not_enabled` when iMessage is not
    switched on for it."""
    with _noted("webhook", via="command", action="test") as facts:
        answer = _ask("POST", "/webhook/test", device=device_id,
                      missing=f"{cloud._target('API')} cannot send a test event yet, so none was sent.")
        if not isinstance(answer, dict) or not isinstance(answer.get("delivered"), bool):
            raise ImessageError(f"{cloud._target('API')} answered with something that is not a webhook test.")
        facts.update(delivered=answer["delivered"], code=answer.get("code"),
                     receiver_status=answer.get("http_status"), duration_ms=answer.get("duration_ms"))
    return answer


def _note_checked(note):
    """What a request says it is for: None, or text of at most MAX_NOTE characters."""
    if note is None:
        return None
    if not isinstance(note, str):
        raise ImessageError(f"the note must be text, at most {MAX_NOTE} characters", code="bad_note")
    note = note.strip()
    if len(note) > MAX_NOTE:
        raise ImessageError(f"the note is {len(note):,} characters; the most is {MAX_NOTE}", code="bad_note")
    return note or None


def request(device_id, note=None):
    """Ask Phone Harness to switch iMessage on for the iPhone `device_id`;
    `note` says what it is for. -> (the status object, made). `made` is False
    when a request was already pending: that one stands, and nothing new was
    asked. ImessageError `imessage_already_enabled` when iMessage is already
    switched on, and `imessage_unavailable` when the service has it closed."""
    with _noted("request", via="command", note=note) as facts:
        note = _note_checked(note)
        answered = {}
        answer = _settings(_ask("POST", "/request", {"note": note} if note else {}, device=device_id,
                                asking=True, answered=answered,
                                missing=f"{cloud._target('API')} does not take a request for iMessage yet, so "
                                        "nothing was requested."))
        made = answered.get("status") != 200       # 202 for a request made now, 200 for one already pending
        facts.update(state=answer["state"], made=made)
    return answer, made


# --- what arrives ---------------------------------------------------------------

def _created(row):
    """When a message was made, in Unix seconds, or None."""
    at = row.get("created_at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        return None
    return at


def _passing(error):
    """Whether a read that failed may well work when it is made again in a
    moment: no answer came (or only part of one), reads are capped for now,
    or the service is in trouble, as while the API restarts for a release.
    iMessage closed on the service is not passing, and neither is any other
    refusal."""
    if isinstance(error, ImessageError):
        return error.code != "imessage_unavailable" and (error.status == 429 or (error.status or 0) >= 500)
    return isinstance(error, (OSError, http.client.HTTPException))


def _cannot_wait(e):
    """Whether the API refused a read for its `wait`. An API from before the
    long-poll answers a query it does not take with a 400 `bad_request` that
    names what a query may hold, and `wait` is not among them. No other 400
    is this one."""
    said = e.body.get("error")
    return (e.status == 400 and e.code == "bad_request" and isinstance(said, str) and said.startswith(TAKES_ONLY)
            and "wait" not in said)


def _waited(device_id, query, since, wait):
    """One read that the API holds until a message made after `since` (Unix
    seconds; None is after the newest one now) is there, or `wait` seconds go
    by. -> (messages, next_since): the oldest PAGE of them, newest first, and
    where the next read starts. None when the API cannot wait: it refused
    `wait`, or it answered without `next_since`, so its answer did not wait
    and is not that page."""
    ask = {"limit": PAGE, **query, **({} if since is None else {"since": since}), "wait": wait}
    try:
        page = cloud._api("GET", _route(device_id, "/messages?" + urllib.parse.urlencode(ask)),
                          timeout=wait + FOLLOW_WAIT_MARGIN)
    except cloud.CloudError as e:
        if _cannot_wait(e):
            return None
        raise _refusal(e, device=device_id) from None
    if not isinstance(page, dict) or "next_since" not in page:
        return None
    rows = page.get("messages") if isinstance(page.get("messages"), list) else []
    return [row for row in rows if isinstance(row, dict)], page["next_since"]


def _there(device_id, query):
    """What is in the history now, newest first, as far back as the read
    after it reaches (FOLLOW_OVERLAP seconds before the newest): none of it
    is new. -> (messages, None)."""
    rows, top = [], None
    for row in _pages(device_id, query):
        at = _created(row)
        if at is not None:
            top = at if top is None else top
            if at <= top - FOLLOW_OVERLAP:
                break
        rows.append(row)
    return rows, None


def _after(device_id, query, low):
    """Every message made after `low` (None: every one), newest first, read
    through every page, so a burst is not cut short. -> (messages, None)."""
    return list(_pages(device_id, {**query, **({} if low is None else {"since": low})})), None


def _onward(after, said, newest):
    """Where the next read that waits starts: the API's `next_since`, and
    never before where this one started. From an API that names none, the
    newest message given."""
    if not isinstance(said, bool) and isinstance(said, (int, float)) and math.isfinite(said):
        return said if after is None else max(after, said)
    return max((at for at in (after, newest) if at is not None), default=None)


_UNREAD = object()      # what a call gives once the command's output is no longer read


def _meanwhile(call, reading):
    """call(), or _UNREAD as soon as `reading()` says that the output is no
    longer read. The call runs in a thread of its own, and `reading` is asked
    every FOLLOW_CHECK seconds until it ends, so a follow ends when whatever
    reads it goes away (`| head -n 1`), not at the next message it writes.
    With `reading` None, it is call()."""
    if reading is None:
        return call()
    done, ended = threading.Event(), []

    def run():
        try:
            ended.append((call(), None))
        except BaseException as error:          # SystemExit too: it is the caller's to raise
            ended.append((None, error))
        finally:
            done.set()
    threading.Thread(target=run, daemon=True).start()
    while not done.wait(FOLLOW_CHECK):
        if not reading():
            return _UNREAD
    answer, error = ended[0]
    if error is not None:
        raise error
    return answer


def _paused(seconds, reading):
    """time.sleep(seconds), with `reading()` asked every FOLLOW_CHECK seconds
    whether the output is still read. -> False as soon as it is not."""
    if reading is None:
        time.sleep(seconds)
        return True
    end = time.monotonic() + seconds
    while reading():
        left = end - time.monotonic()
        if left <= 0:
            return True
        time.sleep(min(left, FOLLOW_CHECK))
    return False


def watch(device_id, direction=None, since=None, every=FOLLOW_EVERY, until=None, note=None, polled=None,
          reading=None):
    """Each message of the iPhone `device_id` made after `since` (Unix
    seconds), once, oldest first, as it arrives. With `since` None it is each
    message that was not in the history when this started. `direction` is
    "inbound", "outbound" or None for both.

    Each read asks the API to wait until a message is there (`wait`, up to
    FOLLOW_WAIT seconds and never past `until`), then for what was made after
    the newest one it gave (`next_since`), so a burst comes a page at a time,
    none skipped and none twice. A message already given is skipped all the
    same. An API from before the long-poll turns `wait` away: `polled()` is
    told, and from then on the history is read every `every` seconds, through
    every page, from FOLLOW_OVERLAP seconds before the newest message seen.

    It ends at `until`, a time.monotonic() deadline, or never; and as soon as
    `reading()` says that the output is no longer read. A read that fails for
    want of an answer, or that the service turns away for now (the API
    restarting for a release, a 429), is made again: after the seconds a 429
    names, else less often while reads keep failing. `note(error)` is told
    when reads start to fail and `note(None)` when they work again. Any other
    refusal is an ImessageError, and it ends this."""
    query = {"direction": direction} if direction else {}
    seen = {}                       # id -> when it was made, for each message a read can still return
    floor, newest = since, None     # nothing made at or before `floor` is given; the newest given so far
    after = since                   # a read that waits asks for what was made after this
    waits = True                    # until the API turns `wait` away
    started = since is not None     # reading every few seconds with no `since`: the first read marks what is there
    failing, wait_more = 0, 0
    while True:
        fresh, asked, held = [], time.monotonic(), 0
        try:
            if waits:
                held = FOLLOW_WAIT if until is None else max(0, min(FOLLOW_WAIT, math.ceil(until - asked)))
                answer = _meanwhile(lambda: _waited(device_id, query, after, held), reading)
                if answer is None:
                    # An API from before the long-poll. Read it every few
                    # seconds from here on, from where the waiting left off,
                    # and at once.
                    waits, started = False, started or after is not None
                    if newest is None and after is not None:
                        floor = after                   # what was there by then is not new
                    if polled:
                        polled()
                    continue
            elif not started:
                # A read that fails here counts for nothing: the next one starts over.
                answer = _meanwhile(lambda: _there(device_id, query), reading)
            else:
                low = max((bound for bound in (floor, None if newest is None else newest - FOLLOW_OVERLAP)
                           if bound is not None), default=None)
                answer = _meanwhile(lambda: _after(device_id, query, low), reading)
            if answer is _UNREAD:
                return
            rows, said = answer
            if not (waits or started):
                seen.update((row.get("id"), _created(row)) for row in rows)
                newest = next((at for at in map(_created, rows) if at is not None), None)
                rows, started = [], True
            for row in reversed(rows):                  # oldest first
                key, at = row.get("id"), _created(row)
                if key in seen or (floor is not None and at is not None and at <= floor):
                    continue
                seen[key] = at
                fresh.append(row)
                newest = at if at is not None and (newest is None or at > newest) else newest
            if waits:
                after = _onward(after, said, newest)
            if newest is not None:                      # what the next read cannot return
                low = max(newest - FOLLOW_OVERLAP, floor if floor is not None else -math.inf)
                for key in [key for key, at in seen.items() if at is not None and at <= low]:
                    del seen[key]
        except (OSError, http.client.HTTPException, ImessageError) as error:
            if not _passing(error):
                raise
            failing += 1
            wait_more = getattr(error, "retry_after", None) or 0
            if failing == 1 and note:
                note(error)
        else:
            if failing and note:
                note(None)
            failing, wait_more = 0, 0
        yield from fresh
        base = FOLLOW_EVERY if waits else every
        if failing:
            # The seconds a 429 names, else doubled while reads keep failing.
            pause = wait_more or min(FOLLOW_PAUSE_MOST, base * 2 ** (failing - 1))
        elif waits:
            # The next read waits on the API, so it is made at once. One that
            # waited and came back at once with nothing new is not: an API
            # that does not hold a read is not asked in a loop.
            pause = base if held and not fresh and time.monotonic() - asked < FOLLOW_EVERY_LEAST else 0
        else:
            pause = every
        if until is not None:
            left = until - time.monotonic()
            if left <= 0:
                return
            pause = min(pause, left)
        if pause and not _paused(pause, reading):
            return


def _receiving(device_id):
    """The phone's iMessage status, when a message can arrive on it. Otherwise
    an ImessageError that says why none can, and what to do."""
    found = _settings(_ask("GET", "", device=device_id))
    state = found["state"]
    if state not in NOTHING_ARRIVES:
        return found
    asked = found.get("request") if isinstance(found.get("request"), dict) else None
    if state == "not_enabled" and asked:
        why = (f"iMessage was requested for this phone {cloud._ago(asked.get('requested_at'))} and is not "
               "switched on yet")
        then = f" `phone-harness cloud imessage status {device_id}` says when it is."
    elif state == "not_enabled":
        why = "iMessage is not switched on for this phone"
        then = f" `phone-harness cloud imessage request {device_id}` asks Phone Harness to switch it on, free."
    elif state == "needs_setup":
        why = "iMessage is switched on for this phone, and the phone is not set up yet"
        then = f" Run `phone-harness cloud imessage setup {device_id}` once."
    else:
        why, then = "iMessage is not available on this service right now", ""
    raise ImessageError(f"{why}, so no message can arrive on it.{then}", code=f"imessage_{state}")


def follow(device_id, show, direction="inbound", since=None, every=FOLLOW_EVERY, began=None, note=None,
           polled=None, reading=None):
    """`phone-harness cloud imessage list --follow`, and `watch`:
    `show(message)` for each message that arrives, once, oldest first (see
    watch), until Ctrl-C, or until whatever reads the output goes away, which
    `reading()` says or the next `show` finds out. It first makes sure that a
    message can arrive (ImessageError when none can), then calls `began()`.
    `polled()` is told when the API cannot wait for a message, and its history
    is read every `every` seconds instead. -> how many were shown."""
    with _noted("follow", via="command", direction=direction or "both", since=since, every=every) as facts:
        facts["messages"] = 0
        since = _since_checked(since)

        def poll():
            facts["polled"] = True
            if polled:
                polled()
        try:
            _receiving(device_id)
            if began:
                began()
            for message in watch(device_id, direction, since, every, note=note, polled=poll, reading=reading):
                show(message)
                facts["messages"] += 1
            facts["ended"] = "stopped"          # what read the output has gone
        except (KeyboardInterrupt, BrokenPipeError):
            facts["ended"] = "stopped"
    return facts["messages"]


# --- the helpers: the iPhone a script is driving -------------------------------

def _session(what):
    """The attached cloud session reached by a control link, or a clear error."""
    sess = cloud.attached()
    if not sess or sess["link"]["kind"] != "control":
        raise Unsupported(CLOUD_ONLY.format(what) + ("" if sess else "; no cloud phone is attached"))
    return sess


def _device(sess):
    """The catalog id of the iPhone a session is on.

    A running iPhone session does not say: its `device` is the word "iPhone".
    So this is the phone `cloud start` named on this machine, else the
    account's one iPhone, else the phone the service names for the session.
    It is never a guess. With several iPhones and nothing that says which, it
    raises, and the error names the command that reads a phone by its name."""
    sid = sess["sid"]
    if sid in _devices:
        return _devices[sid]
    try:
        phones = {entry["id"] for entry in cloud._catalog(cloud._me())
                  if entry.get("platform") == "ios" and entry.get("id")}
        selector = str(sess.get("selector") or "")
        found = {selector[len("id:"):] if selector.startswith("id:") else None,
                 cloud._text_id(sess.get("device_id"))} & phones
        if len(found) != 1 and len(phones) == 1:
            found = phones
        if len(found) != 1:
            found = cloud._session_ids(cloud._api("GET", f"/sessions/{sid}"))[0] & phones
    except cloud.CloudError as e:
        raise ImessageError(cloud._explain(e), code=e.code, status=e.status) from None
    if len(found) != 1:
        raise ImessageError(
            f"nothing says which of this account's {len(phones)} iPhones session {sid} is on (a running "
            "iPhone session does not name its phone). `phone-harness cloud imessage list DEVICE --json` "
            "reads one by its id or label, and a session started on this machine with `phone-harness "
            "cloud start ID` is known", code="unresolved")
    _devices[sid] = next(iter(found))
    return _devices[sid]


def send_imessage(to, text, backend, wait=None):
    """The `send_imessage` helper: one iMessage from the iPhone this script is
    driving, sent as the op `imessage.send` to the session's control URL.
    Prints what became of it in one line, and returns the message. `wait`
    goes with it, as `wait_seconds`, only when it is given.

    An op has no Idempotency-Key, so an answer that is lost is never asked for
    again: that send is `unconfirmed`, and the phone's history says whether it
    went."""
    with _noted("send", via="helper", characters=_characters(text), to=to, text=text) as facts:
        sess = _session("send_imessage")
        if not backend.supports("imessage.send"):
            raise Unsupported("send_imessage: this cloud iPhone does not list the imessage.send op, so "
                              "nothing was sent. `phone-harness cloud imessage status DEVICE` says whether "
                              "iMessage is on for the phone, and `phone-harness cloud imessage send DEVICE TO "
                              "TEXT` sends by the phone's name")
        to, text, wait = _checked(to, text, wait)
        facts["wait_seconds"] = wait

        def post():
            try:
                return backend.send("imessage.send", **_sending(to, text, wait))
            except Unsupported:
                raise
            except (OSError, ValueError) as e:
                raise _unconfirmed(f"No answer came back from the cloud phone ({type(e).__name__})") from None
            except RuntimeError as e:
                answered = getattr(e, "status", None)
                if answered in (401, 404) or isinstance(e, cloud.CloudPhoneError):
                    raise               # the session itself is gone, and its own words say so
                if answered is None:
                    raise _unconfirmed(str(e)[:1].upper() + str(e)[1:]) from None
                raise _refusal(e, sending=True) from None
        message = _message(_once_more_if_busy(post))
        facts.update(status=message["status"], reason=message.get("reason"), id=message.get("id"),
                     characters=_characters(text, message))
        if isinstance(message.get("device_id"), str) and message["device_id"]:
            _devices[sess["sid"]] = message["device_id"]
        print(f"iMessage {outcome(message, waited=bool(wait))}")
    return message


def list_imessages(limit=20, direction=None, since=None):
    """The `list_imessages` helper: the history of the iPhone this script is
    driving, newest first. It is read by the device route, as no op reads."""
    with _noted("list", via="helper") as facts:
        sess = _session("list_imessages")
        limit, query = _listing(limit, direction, since)      # before anything is asked
        found = _read(_device(sess), limit, query)
        facts["messages"] = len(found)
    return found


def _matching(contains, pattern):
    """A test of a message: its text holds `contains`, in any case, and the
    regular expression `pattern` finds something in it. Either may be None,
    and with neither every message matches."""
    if contains is not None and (not isinstance(contains, str) or not contains):
        raise ImessageError("contains must be some text", code="invalid")
    if isinstance(pattern, str):
        try:
            pattern = re.compile(pattern)
        except re.error as e:
            raise ImessageError(f"pattern is not a regular expression Python can read ({e})",
                                code="invalid") from None
    elif pattern is not None and not isinstance(pattern, re.Pattern):
        raise ImessageError("pattern must be a regular expression, as text or compiled", code="invalid")
    folded = contains.casefold() if contains else None

    def matches(message):
        text = message.get("text")
        if not isinstance(text, str):           # erased: nothing to match
            return folded is None and pattern is None
        return ((folded is None or folded in text.casefold())
                and (pattern is None or pattern.search(text) is not None))
    return matches


def _named(phone):
    """The catalog id of the iPhone a script names: its id or its label, or
    "ios" when the account has one iPhone."""
    if not isinstance(phone, str) or not phone.strip():
        raise ImessageError('phone must be an iPhone\'s catalog id or label, or "ios"', code="invalid")
    try:
        return cloud._iphone(phone)["id"]
    except cloud._Refused as refused:
        raise ImessageError(str(refused), code=refused.word) from None
    except cloud.CloudError as e:
        raise ImessageError(cloud._explain(e), code=e.code, status=e.status) from None


def wait_for_imessage(phone=None, contains=None, pattern=None, since=None, timeout=WAIT_FOR):
    """The `wait_for_imessage` helper: the first inbound message that arrives
    on an iPhone and matches (see _matching), for a one-time code or a reply.
    `phone` is the iPhone's catalog id or label, or "ios"; None is the cloud
    iPhone this script is driving. Only a message made after `since` (Unix
    seconds) counts, or with None one that was not there when this started:
    pass the time from before the code was asked for, so a code that arrives
    before this call is not missed. Each read waits on the API for a message
    to arrive, as `watch` says; an API from before that is read every
    FOLLOW_EVERY seconds.

    ImessageTimeout, a TimeoutError, when none has arrived in `timeout`
    seconds. An ImessageError at once when no message can arrive on the phone
    (iMessage closed, not switched on, or the phone not set up)."""
    with _noted("wait", via="helper") as facts:
        matches = _matching(contains, pattern)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 <= timeout < math.inf:
            raise ImessageError("timeout must be a number of seconds, 0 or more", code="invalid")
        since = _since_checked(since)
        until = time.monotonic() + timeout
        device = _device(_session("wait_for_imessage")) if phone is None else _named(phone)
        _receiving(device)
        failed, read = [None], 0
        for message in watch(device, "inbound", since, FOLLOW_EVERY, until=until,
                             note=lambda error: failed.__setitem__(0, error)):
            read += 1
            if matches(message):
                facts.update(messages=read, id=message.get("id"))
                return message
        facts["messages"] = read
        raise ImessageTimeout(
            f"No inbound iMessage{' that matches' if contains or pattern else ''} arrived within {timeout:g}s"
            + (f"; the last read failed ({failed[0]})" if failed[0] else "")
            + f". `phone-harness cloud imessage list {device} --inbound` shows what did arrive.", code="timeout")
