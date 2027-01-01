"""Native phone chooser and one isolated interactive owner viewer per cloud tab."""
from dataclasses import replace
from pathlib import Path
import threading
import time

import AppKit as A
import Foundation as F
import objc
import WebKit as W

import cloud_client as api
from devices import ListDocument, active_phones, line, states
from preview_ui import BRAND, CLOUD, INK, MUTED, PAPER, Paper, ReceiverCard, icon, illustration, label, session_button


VIEWER_LAYOUT = Path(__file__).with_name("cloud_viewer.js").read_text(encoding="utf-8")


def main(callback):
    F.NSOperationQueue.mainQueue().addOperationWithBlock_(callback)


def background(operation, complete):
    def worker():
        try:
            result = operation()
        except (Exception, SystemExit) as error:
            main(lambda error=error: complete(None, error))
        else:
            main(lambda: complete(result, None))
    threading.Thread(target=worker, daemon=True).start()


def confirm(window, title, detail, action, accepted):
    alert = A.NSAlert.new()
    alert.setMessageText_(title)
    alert.setInformativeText_(detail)
    alert.addButtonWithTitle_(action)
    alert.addButtonWithTitle_("Cancel")
    alert.beginSheetModalForWindow_completionHandler_(
        window, lambda choice: accepted() if choice == A.NSAlertFirstButtonReturn else None)


def confirm_start(window, phone, minutes, accepted):
    if phone.temporary:
        detail = "Temporary Android starts fresh. Its data is discarded when the session ends."
    elif phone.platform == "android":
        detail = "Saved Android keeps your data between sessions."
    else:
        detail = f"iPhone · {phone.id}"
    confirm(window, f"Start {phone.display_name()} for {minutes} min?",
            f"{detail}\nThis uses your Phone Harness Cloud plan or credits. "
            "Closing the tab keeps the session running. Use the power button to end it early.",
            "Start Session", accepted)


def ending(window, phone, accepted, sid=None):
    name = phone.display_name(sid)
    warning = "This discards the temporary phone’s data. " if phone.temporary else ""
    confirm(window, f"End the session on {name}?",
            warning + "This stops the cloud phone for every viewer and any CLI scripts using this session. "
            "To leave it running, close the tab instead.", "End Session", accepted)


def power(parent, owner):
    b = session_button(parent, "", owner, "endSession:")
    b.destructive = True
    b.restyle(False)
    b.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("power", None))
    b.setImagePosition_(A.NSImageOnly)
    b.setToolTip_("End Cloud Session")
    b.setAccessibilityLabel_("End Cloud Session")
    return b


def cloud_mark(parent, x, y):
    logo = illustration(parent, "phone", ((x - 4, y), (32, 32)), "Phone Harness")
    brand = line(parent, "Phone Harness", x + 29, y + 5, 140, 17)
    brand.setFont_(A.NSFont.systemFontOfSize_weight_(17, A.NSFontWeightBold))
    end = round(brand.cell().cellSize().width) + 34
    suffix = line(parent, "/ cloud", x + end, y + 3, 72, 12, MUTED)
    suffix.setFont_(A.NSFont.monospacedSystemFontOfSize_weight_(12, A.NSFontWeightMedium))
    return logo, brand, suffix


class CloudAccount(Paper):
    """Settings owns the browser approval flow. The CLI owns the login."""
    job = code = login = None
    signing_out = False

    @objc.python_method
    def build(self, board):
        self.board = board
        # The sheet can invalidate a larger area than the Account pane.
        self.setClipsToBounds_(True)
        w, h = self.bounds().size
        self.logo, self.brand, self.suffix = cloud_mark(self, round((w - 216) / 2), h - 51)
        self.headline = label(self, 26, A.NSFontWeightBold)
        self.accent = label(self, 26, A.NSFontWeightBold, BRAND)
        self.accent.setStringValue_("its own phone.")
        self.accent.setFrame_(((0, h - 118), (w, 32)))
        self.card = ReceiverCard.alloc().initWithFrame_(((4, 17), (w - 8, h - 150)))
        self.addSubview_(self.card)
        w, h = self.card.bounds().size
        self.caption = line(self.card, "", 17, h - 34, w - 34, 11, MUTED)
        self.caption.setFont_(A.NSFont.monospacedSystemFontOfSize_weight_(11, A.NSFontWeightMedium))
        self.message = label(self.card, 13)
        self.message.setAlignment_(A.NSTextAlignmentLeft)
        self.message.setFrame_(((17, h - 89), (w - 34, 52)))
        self.primary = session_button(self.card, "", self, "retry:")
        self.primary.setFrame_(((16, 51), (w - 32, 38)))
        self.primary.setFont_(A.NSFont.systemFontOfSize_weight_(14, A.NSFontWeightSemibold))
        self.secondary = A.NSButton.buttonWithTitle_target_action_("", self, "retry:")
        self.secondary.setBordered_(False)
        self.secondary.setFont_(A.NSFont.systemFontOfSize_(13))
        self.secondary.setFrame_(((16, 10), (w - 32, 32)))
        self.card.addSubview_(self.secondary)

    @objc.python_method
    def display(self, caption, message, action=None, alternate=None, *, signed=False):
        w, h = self.bounds().size
        self.headline.setStringValue_("Your cloud account" if signed else "Give your agent")
        self.headline.setFrame_(((0, h - (104 if signed else 90)), (w, 32)))
        self.accent.setHidden_(signed)
        self.caption.setStringValue_(caption)
        self.message.setStringValue_(message)
        for item, spec in ((self.primary, action), (self.secondary, alternate)):
            item.setHidden_(spec is None)
            item.setTitle_(spec[0] if spec else "")
            item.setAction_(spec[1] if spec else None)
        self.primary.brand = bool(action and action[1] == "signIn:")
        self.primary.restyle(False)
        self.secondary.setContentTintColor_(INK if signed else CLOUD)

    @objc.python_method
    def cancel_pending(self):
        if self.signing_out:
            return
        if self.job:
            self.job.set()
            self.job = None
        self.code = None
        self.message.setStringValue_("")

    @objc.python_method
    def refresh(self):
        if self.job or self.signing_out:
            return
        if api.uses_api_key():
            self.display("API KEY", "The app uses an environment API key. Remove it to use browser sign-in.",
                         signed=True)
            return
        try:
            self.login = api.login_stamp()
        except api.Problem:
            self.display("ACCOUNT UNAVAILABLE", "Couldn’t read the CLI login.", ("Retry", "retry:"))
            return
        if self.login is None:
            self.signed_out()
            return
        self.display("ACCOUNT", "Checking the shared CLI login…", signed=True)
        cancel = self.job = threading.Event()

        def check():
            # Keep the profile, email and token out of the window.
            api.account()
            return api.login_stamp()

        def finish(stamp, error):
            if cancel.is_set():
                return
            self.job = None
            if isinstance(error, api.SignInRequired) or getattr(error, "status", None) == 401:
                self.signed_out()
            elif error:
                self.display("OFFLINE", "Couldn’t check your saved CLI login.", ("Retry", "retry:"),
                             ("Sign Out…", "confirmLogout:"), signed=True)
            elif stamp is None:
                self.signed_out()
            else:
                self.login = stamp
                self.display("SIGNED IN", "BetterMirroring and the Phone Harness CLI share this login on your Mac.",
                             ("Sign Out…", "confirmLogout:"), signed=True)
        background(check, finish)

    @objc.python_method
    def signed_out(self, message="Continue in your browser to sign in to BetterMirroring and the CLI on this Mac."):
        self.display("SIGN IN", message, ("Sign In with Browser ↗", "signIn:"),
                     ("No account yet? Create one ↗", "createAccount:"))

    def retry_(self, sender):
        self.cancel_pending()
        self.refresh()

    def createAccount_(self, sender):
        if A.NSWorkspace.sharedWorkspace().openURL_(F.NSURL.URLWithString_(api.cloud.SIGNUP)):
            self.signed_out("After creating your account in the browser, sign in here to connect the CLI.")
        else:
            self.signed_out("Couldn’t open your browser. Please try again.")

    def signIn_(self, sender):
        if self.job or self.isHiddenOrHasHiddenAncestor():
            return
        cancel = self.job = threading.Event()
        self.display("SIGN IN", "Opening your browser…", ("Cancel", "retry:"))

        def present(url, code):
            def show():
                if cancel.is_set():
                    return
                if not A.NSWorkspace.sharedWorkspace().openURL_(F.NSURL.URLWithString_(url)):
                    self.cancel_pending()
                    self.signed_out("Couldn’t open your browser. Please try again.")
                    return
                self.code = code
                self.display("SIGN IN", "Approve the sign-in in your browser. Only show the code if prompted.",
                             ("Cancel", "retry:"), ("Show one-time code", "showCode:"))
            main(show)

        def finish(_, error):
            if cancel.is_set():
                return
            self.job = self.code = None
            if error:
                self.signed_out("Sign-in didn’t finish. Check your browser and try again.")
            else:
                self.refresh()
        background(lambda: api.sign_in(cancel, present), finish)

    def showCode_(self, sender):
        if self.code:
            self.display("SIGN IN", f"One-time code  {self.code}", ("Cancel", "retry:"))

    def confirmLogout_(self, sender):
        self.display("SIGN OUT ON THIS MAC?", "This signs out the CLI and disconnects cloud viewers. "
                     "Running sessions can still use credits.", ("Cancel", "retry:"), ("Sign Out", "signOut:"),
                     signed=True)

    def signOut_(self, sender):
        if self.job or self.signing_out or self.isHiddenOrHasHiddenAncestor():
            return
        expected = self.login
        self.signing_out = True
        self.window().done.setEnabled_(False)
        self.display("ACCOUNT", "Signing out…", signed=True)

        def finish(_, error):
            self.signing_out = False
            self.window().done.setEnabled_(True)
            if error:
                self.display("SIGN OUT", "Couldn’t confirm sign-out. Refresh to check the CLI login.",
                             ("Refresh", "retry:"), signed=True)
                return
            if self.board:
                self.board.chooser.disconnect_viewers()
            self.refresh()
        background(lambda: api.sign_out(expected), finish)


class PhoneChooser(A.NSView):
    """One entry point. Local choices never wait on the cloud catalog."""
    @objc.python_method
    def build(self, board):
        self.board = board
        self.title = line(self, "Add a phone", 0, 0, 180, 23, bold=True)
        self.done = session_button(self, "Done", self, "done:")
        self.search = A.NSSearchField.new()
        self.search.setControlSize_(A.NSControlSizeLarge)
        self.search.setPlaceholderAttributedString_(F.NSAttributedString.alloc().initWithString_attributes_(
            "Search phones", {A.NSForegroundColorAttributeName: MUTED}))
        self.search.setAccessibilityLabel_("Search local and cloud phones")
        self.search.setToolTip_("Search by name, platform, receiver code or cloud ID")
        self.search.setSendsSearchStringImmediately_(True)
        self.search.setTarget_(self)
        self.search.setAction_("filterPhones:")
        self.addSubview_(self.search)
        self.new_local = session_button(self, "Set up a new iPhone", board, "addLocal:", True)
        self.new_local.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("plus", None))
        self.new_local.setImagePosition_(A.NSImageLeft)
        self.new_local.setImageHugsTitle_(True)
        self.new_local.setToolTip_("Mirror a local iPhone with AirPlay")
        self.note = label(self, 12, color=MUTED)
        self.note.setStringValue_("Closing a cloud tab keeps the session running.")
        self.scroll = A.NSScrollView.new()
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.scroll.setDrawsBackground_(False)
        self.document = ListDocument.new()
        self.scroll.setDocumentView_(self.document)
        self.addSubview_(self.scroll)
        self.cloud_header = A.NSView.new()
        self.logo, self.brand, self.suffix = cloud_mark(self.cloud_header, 0, 4)
        self.account_link = session_button(self.document, "Account Settings…", board, "settings:")
        self.account_link.setToolTip_("Open Settings → Account")
        self.open_all = session_button(self.cloud_header, "Open all", self, "openAll:")
        self.refresh = icon(self.cloud_header, self, "refresh:", "arrow.clockwise", "Refresh cloud phones")
        self.info = label(self.document, 13, color=MUTED)
        self.info.setAlignment_(A.NSTextAlignmentLeft)
        self.login = None
        self.document.addSubview_(self.cloud_header)
        self.job = None
        self.rows = {}
        self.local_rows = {}
        self.open_rows = {}
        self.open_snapshot = []
        self.catalog = []
        self.stopping = False
        self.setHidden_(True)
        board.root.addSubview_(self)

    def drawRect_(self, rect):
        PAPER.setFill()
        A.NSRectFill(rect)

    @objc.python_method
    def open_sessions(self):
        # An open tab is a property of this window. A cloud session ID in
        # the catalog alone may belong to a CLI or a disconnected viewer.
        opened = []
        local = active_phones(self.board)
        for phone in self.board.book.saved.values():
            pane = local.get(phone)
            if not pane:
                continue
            code = pane.session.name.split()[-1]
            if pane.session.stopping:
                status = "Stopping…"
            elif states(phone, pane)[1] != "Live":
                status = "Waiting for iPhone"
            elif pane.pending_phone:
                status = "Verify phone"
            else:
                status = "Live in session"
            opened.append((phone, pane, pane.session, f"{status} · Local {code}"))
        for pane in self.board.panes:
            if not isinstance(pane, CloudPane) or pane.finished or pane.disposed:
                continue
            phone = replace(pane.link.phone, sid=pane.link.sid)
            if not pane.retry.isHidden():
                status = "Reconnect needed"
            elif pane.viewer_ready and pane.viewer and pane.deadline > time.time():
                status = "Live in session"
            else:
                status = "Connecting…" if phone.sid else "Starting…"
            opened.append((phone, pane, pane.link, f"{status} · Cloud"))
        return opened

    @objc.python_method
    def sessions_changed(self):
        if not self.isHidden() and self.open_snapshot != self.open_sessions():
            self.resize()

    def filterPhones_(self, sender):
        self.resize()
        self.document.scrollPoint_((0, 0))

    @objc.python_method
    def choices(self, terms):
        def matches(phone, extra=""):
            if isinstance(phone, api.Phone):
                text = f"cloud {phone.system} {phone.detail} {phone.display_name()} {phone.id}"
            else:
                text = f"local saved iphone {phone.label}"
            text = f"{text} {extra}".casefold()
            return all(term in text for term in terms)

        self.open_snapshot = self.open_sessions()
        local_tabs = set()
        cloud_tabs = set()
        for phone, pane, _, _ in self.open_snapshot:
            if isinstance(pane, CloudPane):
                cloud_tabs.add((phone.key, phone.sid))
                # Suppress a stale Start option for the same assigned phone.
                # Temporary emulators are identified only by their session.
                if not phone.temporary:
                    cloud_tabs.add((phone.key, None))
            else:
                local_tabs.add(phone)
        saved = [p for p in self.board.book.saved.values() if p not in local_tabs and matches(p)]
        cloud = [p for p in self.catalog if (p.key, p.sid) not in cloud_tabs and matches(p)]
        opened = [item for item in self.open_snapshot if matches(item[0], "open " + item[3])]
        return saved, cloud, opened

    @objc.python_method
    def unopened_sessions(self, cloud):
        # Only join listed sessions. Never replace an active viewer based
        # on a stale catalog entry for the same device or saved profile.
        busy = {phone.key for phone, pane, _, _ in self.open_snapshot
                if isinstance(pane, CloudPane) and not phone.temporary}
        sessions = {}
        for phone in cloud:
            if not phone.sid or phone.key in busy or phone.state in api.ENDED_STATES:
                continue
            sessions.setdefault((phone.uid, phone.sid), phone)
            if not phone.temporary:
                busy.add(phone.key)
        return list(sessions.values())

    @objc.python_method
    def resize(self):
        w, h = self.board.root.bounds().size
        self.setFrame_(self.board.root.bounds())
        width = min(w - 32, 500)
        x = round((w - width) / 2)
        terms = self.search.stringValue().casefold().split()
        saved, cloud, opened = self.choices(terms)
        viewport = min(570, h - 150)
        compact = viewport < 400
        step, row = (56, 50) if compact else (74, 66)
        title_y, detail_y = (25, 5) if compact else (34, 10)
        local_y = 26 if compact else 32
        show_local = bool(saved) or (not terms and not self.board.book.saved)
        show_cloud = not terms or bool(cloud) or not self.catalog
        gap = 8 if compact else 12
        cloud_y = (local_y + (step * len(saved) if saved else 32) + gap) if show_local else 0
        rows_y = cloud_y + (44 if show_cloud else 0)
        height = rows_y + (step * len(cloud) if self.catalog else 54)
        if opened:
            open_y = height + (gap if height else 0)
            height = open_y + local_y + step * len(opened)
        no_results = terms and not (saved or cloud or opened)
        if no_results:
            height += 36
        top = round((h + viewport + 150) / 2)
        self.title.setFrame_(((x, top - 46), (width - 80, 32)))
        self.done.setFrame_(((x + width - 66, top - 46), (66, 32)))
        self.search.setFrame_(((x, top - 94), (width - 190, 34)))
        self.new_local.setFrame_(((x + width - 180, top - 95), (180, 36)))
        self.scroll.setFrame_(((x, top - 110 - viewport), (width, viewport)))
        self.note.setFrame_(((x, top - 145 - viewport), (width, 30)))
        for child in list(self.document.subviews()):
            if child not in (self.cloud_header, self.info, self.account_link):
                child.removeFromSuperview()
        self.rows.clear()
        self.local_rows.clear()
        self.open_rows.clear()
        self.document.setFrameSize_((width, height))
        width = self.scroll.contentSize().width
        self.document.setFrameSize_((width, height))
        if show_local:
            line(self.document, "Saved on this Mac", 0, 3, width, 15, INK, True)
        if show_local and not saved:
            line(self.document, self.board.book.error or "No saved iPhones yet.", 0, 31, width, 13, MUTED)
        if no_results:
            line(self.document, "No matching phones", 0, height - 30, width, 14, MUTED)
        for i, phone in enumerate(saved):
            card = ReceiverCard.alloc().initWithFrame_(((0, local_y + step * i), (width, row)))
            self.document.addSubview_(card)
            line(card, phone.label, 14, title_y, width - 138, 14, bold=True)
            line(card, "Local iPhone", 14, detail_y, width - 138, 12, MUTED)
            action = "Reconnect" if phone.viewed else "Set up"
            enter = session_button(card, action, self, "local:")
            enter.setFrame_(((width - 108, row / 2 - 16), (96, 32)))
            enter.setAccessibilityLabel_(f"{action} {phone.label} on this Mac")
            self.local_rows[enter] = phone
        self.cloud_header.setHidden_(not show_cloud)
        self.cloud_header.setFrame_(((0, cloud_y), (width, 40)))
        count = len(self.unopened_sessions(cloud))
        self.open_all.setHidden_(not count)
        self.open_all.setFrame_(((width - 116, 4), (78, 32)))
        scope = "matching " if terms else ""
        hint = f"Open {count} {scope}running cloud session{'s' if count != 1 else ''} in tabs"
        self.open_all.setAccessibilityLabel_(hint)
        self.open_all.setToolTip_(hint + ". No new sessions will start.")
        self.refresh.setFrame_(((width - 34, 4), (32, 32)))
        info_width = width if self.account_link.isHidden() else width - 148
        info_height = min(46, self.info.cell().cellSizeForBounds_(((0, 0), (info_width, 80))).height + 2)
        self.info.setFrame_(((0, rows_y + (46 - info_height) / 2), (info_width, info_height)))
        self.account_link.setFrame_(((width - 144, rows_y + 6), (142, 34)))
        for i, phone in enumerate(cloud):
            card = ReceiverCard.alloc().initWithFrame_(((0, rows_y + step * i), (width, row)))
            self.document.addSubview_(card)
            room = width - (155 if phone.sid else 117)
            name = phone.display_name()
            title = line(card, name, 14, title_y, room, 14, bold=True)
            title.setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
            title.setToolTip_(f"{name} · {phone.detail}")
            state = phone.state.replace("_", " ").capitalize()
            if phone.platform == "android" and phone.available and not phone.sid:
                state = "Starts fresh" if phone.temporary else "Keeps your data"
            line(card, f"{phone.detail} · {state}", 14, detail_y, room, 12, CLOUD if phone.sid else MUTED)
            if phone.sid:
                stop = power(card, self)
                stop.setFrame_(((width - 45, row / 2 - 17), (32, 34)))
                stop.setAccessibilityLabel_(f"End session on {name}, {phone.detail}")
                self.rows[stop] = phone
            if phone.available:
                action = "Open" if phone.sid else "Start…"
                button = session_button(card, action, self, "choose:")
                button.setFrame_(((width - (130 if phone.sid else 93), row / 2 - 17), (78, 34)))
                button.setAccessibilityLabel_(f"{action} {name}, {phone.detail}")
                self.rows[button] = phone

        if opened:
            line(self.document, "Already open", 0, open_y, width, 15, MUTED, True)
        for i, entry in enumerate(opened):
            phone, pane, _, detail = entry
            is_cloud = isinstance(pane, CloudPane)
            name = phone.display_name() if is_cloud else phone.label
            can_end = is_cloud and phone.sid and not pane.changing and any(
                item.key == phone.key and item.sid == phone.sid for item in self.catalog)
            card = ReceiverCard.alloc().initWithFrame_(((0, open_y + local_y + step * i), (width, row)))
            card.muted = True
            self.document.addSubview_(card)
            left = width - (130 if can_end else 93)
            title = line(card, name, 14, title_y, left - 24, 14, MUTED, True)
            title.setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
            line(card, detail, 14, detail_y, left - 24, 12, MUTED)
            enter = session_button(card, "Open", self, "openTab:")
            enter.setFrame_(((left, row / 2 - 17), (78, 34)))
            enter.setAccessibilityLabel_(f"Open tab for {name}, {detail}")
            enter.setToolTip_(f"Open the existing tab for {name}")
            enter.setEnabled_(not self.stopping)
            self.open_rows[enter] = entry
            if is_cloud:
                self.rows[enter] = phone
            else:
                self.local_rows[enter] = phone
            if can_end:
                stop = power(card, self)
                stop.setFrame_(((width - 45, row / 2 - 17), (32, 34)))
                stop.setAccessibilityLabel_(f"End session on {name}, {phone.detail}")
                self.rows[stop] = phone

    def openAll_(self, sender):
        if self.isHidden() or self.stopping or self.board.window.attachedSheet():
            return
        self.sync_login()
        if self.job:
            return
        _, cloud, _ = self.choices(self.search.stringValue().casefold().split())
        phones = self.unopened_sessions(cloud)
        if phones:
            self.board.open_cloud_tabs(phones)

    def openTab_(self, sender):
        entry = self.open_rows.get(sender)
        if not entry or self.stopping or self.board.window.attachedSheet():
            return
        if entry not in self.open_sessions():
            self.resize()
            return
        # Open is navigation only. Don't run the start/reconnect flows or
        # change the input association, even if the receiver just stopped.
        self.board.in_grid = False
        self.board.show(entry[1])

    def local_(self, sender):
        phone = self.local_rows.get(sender)
        if (not self.stopping and phone and self.board.book.saved.get(phone.slot) is phone):
            self.board.listing.open_phone(phone, active_phones(self.board).get(phone))

    @objc.python_method
    def display(self, message="", sign=False):
        self.info.setStringValue_("Sign in to use cloud phones." if sign else message)
        self.account_link.setHidden_(not sign)
        self.search.setEnabled_(not self.stopping)
        self.new_local.setEnabled_(not self.stopping)
        self.info.setHidden_(bool(self.catalog))
        self.refresh.setEnabled_(not self.stopping)
        self.done.setEnabled_(not self.stopping)
        self.resize()

    @objc.python_method
    def task(self, operation, complete):
        if self.job:
            self.job.set()
        cancel = self.job = threading.Event()

        def finish(result, error):
            if not cancel.is_set():
                self.job = None
                complete(result, error)
        background(lambda: operation(cancel), finish)

    def refresh_(self, sender):
        if self.stopping:
            return
        self.catalog = []
        self.display("Loading phones…")
        self.task(lambda _: api.catalog(), self.loaded)

    @objc.python_method
    def sync_login(self):
        if self.isHidden() or self.job or self.stopping or api.uses_api_key() or self.window().attachedSheet():
            return
        try:
            changed = self.login != api.login_stamp()
        except api.Problem:
            changed = True
        if changed:
            self.refresh_(None)

    @objc.python_method
    def loaded(self, result, error):
        try:
            self.login = api.login_stamp()
        except api.Problem as problem:
            self.display(str(problem))
            return
        if error:
            signed_out = isinstance(error, api.SignInRequired) or getattr(error, "status", None) == 401
            if signed_out:
                self.disconnect_viewers()
            self.display(api.explain(error), sign=signed_out)
            return
        self.catalog, _ = result
        if self.catalog:
            self.disconnect_viewers(except_uid=self.catalog[0].uid)
        self.display("No cloud phones available.")

    @objc.python_method
    def disconnect_viewers(self, except_uid=None):
        # Drop WebKit grants on a shared account change. Never end remote
        # sessions or move a tab to another account by matching a name.
        for pane in self.board.panes:
            if (isinstance(pane, CloudPane) and not pane.finished
                    and pane.link.phone.uid != except_uid):
                pane.ended("Account disconnected. Sign in again to reconnect. The session may still be running.")

    def done_(self, sender):
        if not self.stopping:
            self.board.show(self.board.current)

    @objc.python_method
    def dismiss(self):
        if self.job:
            self.job.set()
            self.job = None
        self.catalog = []
        self.search.setStringValue_("")
        self.login = None
        self.local_rows.clear()
        self.rows.clear()
        self.open_rows.clear()
        self.open_snapshot = []
        self.setHidden_(True)

    def choose_(self, sender):
        phone = self.rows.get(sender)
        if not phone:
            return
        existing = self.board.cloud_tab(phone)
        if existing and existing.changing:
            self.board.show(existing)
            return
        if phone.sid:
            self.board.open_cloud(phone, None)
            return
        try:
            minutes = api.duration()
        except api.Problem as error:
            self.catalog = []
            self.display(str(error))
            return
        confirm_start(self.window(), phone, minutes, lambda: self.board.open_cloud(phone, minutes))

    def endSession_(self, sender):
        phone = self.rows.get(sender)
        if not phone:
            return

        def stop():
            self.stopping = True
            self.catalog = []
            self.display("Ending session…")

            def finish(_, error):
                self.stopping = False
                if error:
                    self.display("Couldn’t confirm the session ended. Refresh to check.\n" + api.explain(error))
                else:
                    tab = self.board.cloud_tab(phone)
                    if tab and tab.link.sid == phone.sid:
                        tab.ended()
                    self.refresh_(None)
            self.task(lambda _: api.Connection(phone).end(), finish)
        ending(self.window(), phone, stop)


# Display order, accessibility label, compact SF Symbol and full button width.
BUTTON_STYLE = {
    "nav.home": ("Home", "house", 82),
    "nav.back": ("Back", "chevron.left", 62),
    "nav.recents": ("Recents", "rectangle.on.rectangle", 74),
    "device.wake": ("Wake", "sun.max", 60),
    "input.keyboard": ("Keyboard", "keyboard", 86),
    "screen.capture": ("Screenshot", "camera", 102),
    "device.rotate": ("Rotate", "rotate.right", 72),
}


class PhoneViewer(W.WKWebView):
    """Reflect interaction in the tab strip without intercepting WebKit input."""

    @objc.python_method
    def engage(self):
        pane = self.navigationDelegate()
        if pane and pane.viewer is self:
            pane.dashboard.engage(pane)

    def mouseDown_(self, event):
        self.engage()
        objc.super(PhoneViewer, self).mouseDown_(event)

    def keyDown_(self, event):
        self.engage()
        objc.super(PhoneViewer, self).keyDown_(event)

    def scrollWheel_(self, event):
        self.engage()
        objc.super(PhoneViewer, self).scrollWheel_(event)


class CloudPane(F.NSObject):
    """WebKit owns direct screen input. The native buttons use this cloud session's API."""
    session = controls = device = None

    @objc.python_method
    def build(self, board, phone):
        self.dashboard = board
        self.link = api.Connection(phone)
        self.view = A.NSView.new()
        self.spinner = A.NSProgressIndicator.new()
        self.spinner.setStyle_(A.NSProgressIndicatorStyleSpinning)
        self.spinner.setDisplayedWhenStopped_(False)
        self.view.addSubview_(self.spinner)
        self.name = label(self.view, 21, A.NSFontWeightSemibold)
        self.name.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.message = label(self.view, 14, color=MUTED)
        self.status = label(self.view, 12, A.NSFontWeightMedium, CLOUD)
        self.status.setAlignment_(A.NSTextAlignmentLeft)
        self.status.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.retry = session_button(self.view, "Reconnect", self, "reconnect:", True)
        self.stop = icon(self.view, self, "endSession:", "power", "End Cloud Session")
        self.stop.setContentTintColor_(BRAND)
        self.refresh = session_button(self.view, "Reconnect", self, "reconnect:")
        self.refresh.setToolTip_("Reconnect the viewer to this running session")
        self.refresh.setAccessibilityLabel_("Reconnect cloud viewer")
        self.divider = A.NSBox.new()
        self.divider.setBoxType_(A.NSBoxSeparator)
        self.view.addSubview_(self.divider)
        self.actions = {}
        self.clear_buttons()
        self.viewer = None
        self.viewer_ready = False
        self.timer = None
        self.disposed = self.busy = self.finished = self.changing = False
        self.deadline = self.next_check = 0
        self.notice("Opening…" if phone.sid else "Starting…")

    @objc.python_method
    def notice(self, text, retry=False, loading=False):
        phone = self.link.phone
        source = "Cloud" if phone.platform == "ios" else f"Cloud · {phone.detail}"
        status = f"{source} · {text}"
        self.idle_status = text == "Viewer open"
        if loading or (phone.platform == "android" and self.idle_status):
            status = source
        elif self.viewer and not self.idle_status:
            status = text
        self.status.setStringValue_(status)
        if retry or self.viewer:
            self.spinner.stopAnimation_(None)
        else:
            self.spinner.startAnimation_(None)
        self.status.setToolTip_(f"{source} · {text}")
        name = phone.display_name(self.link.sid)
        self.name.setStringValue_(name)
        self.name.setToolTip_(name)
        self.message.setStringValue_(text)
        self.retry.setHidden_(not retry)
        self.position_message()
        self.retry.setAccessibilityLabel_(f"Reconnect {name}")
        self.stop.setEnabled_(bool(self.link.sid) and not self.finished and not self.changing)
        self.refresh.setHidden_(self.viewer is None)
        if hasattr(self, "tile"):
            self.tile.update(self, self.dashboard.current is self)
            self.dashboard.chooser.sessions_changed()

    @objc.python_method
    def already_open(self, phone):
        return bool(phone.sid and self.link.sid == phone.sid and not self.finished and self.retry.isHidden())

    @objc.python_method
    def begin(self, phone, minutes):
        # Replace the session, not the pane. Operations started on the old
        # connection must never update the replacement viewer or its controls.
        self.unload()
        self.link = link = api.Connection(phone)
        self.finished = False
        self.changing = self.busy = True
        self.notice("Opening…" if phone.sid else "Starting…")
        if not self.timer:
            self.timer = F.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                1, self, "tick:", None, True)

        def finish(_, error):
            if self.disposed or self.link is not link or self.finished:
                return
            self.changing = self.busy = False
            if error:
                self.ended(api.explain(error))
            else:
                self.notice("Connecting…")
                self.poll()
        background(lambda: link.open(minutes), finish)

    @objc.python_method
    def poll(self):
        if self.busy or self.finished or self.disposed:
            return
        self.busy = True
        need = self.viewer is None
        link = self.link

        def finish(result, error):
            if self.disposed or self.link is not link or self.finished:
                return
            self.busy = False
            if isinstance(error, api.Ended):
                self.ended()
            elif error:
                self.unload()
                self.notice(api.explain(error), retry=True)
            elif isinstance(result, api.Loading):
                self.unload()
                self.notice(result.text, loading=True)
                self.next_check = time.monotonic() + 2
            elif need:
                self.load(result)
            elif self.viewer is None and self.retry.isHidden():
                # Reconnect was clicked during the periodic session check.
                self.poll()
            else:
                self.next_check = time.monotonic() + 12
        background(lambda: link.check(need), finish)

    def tick_(self, timer):
        if self.finished or self.changing or not self.retry.isHidden():
            return
        if self.viewer and time.time() >= self.deadline:
            self.unload()
            self.notice("Checking session…")
            self.next_check = 0
            self.poll()
        elif time.monotonic() >= self.next_check:
            self.poll()

    @objc.python_method
    def load(self, grant):
        config = W.WKWebViewConfiguration.new()
        config.setWebsiteDataStore_(W.WKWebsiteDataStore.nonPersistentDataStore())
        config.setMediaTypesRequiringUserActionForPlayback_(W.WKAudiovisualMediaTypeNone)
        if self.link.phone.platform == "ios":
            script = W.WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
                VIEWER_LAYOUT, W.WKUserScriptInjectionTimeAtDocumentEnd, True)
            config.userContentController().addUserScript_(script)
        self.viewer = PhoneViewer.alloc().initWithFrame_configuration_(self.view.bounds(), config)
        self.viewer.setUnderPageBackgroundColor_(PAPER)
        self.viewer.setNavigationDelegate_(self)
        self.viewer.setAllowsBackForwardNavigationGestures_(False)
        self.viewer.setAccessibilityLabel_("Cloud phone " + self.link.phone.display_name(self.link.sid))
        self.deadline = grant.expires
        self.next_check = time.monotonic() + 12
        self.notice("Connecting viewer…")
        self.layout()
        self.viewer.loadRequest_(F.NSURLRequest.requestWithURL_(F.NSURL.URLWithString_(grant.url)))

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, decide):
        url = action.request().URL().absoluteString()
        ok = view == self.viewer and action.targetFrame() and api.viewer_allowed(url, self.link.phone.platform)
        decide(W.WKNavigationActionPolicyAllow if ok else W.WKNavigationActionPolicyCancel)

    def webView_decidePolicyForNavigationResponse_decisionHandler_(self, view, response, decide):
        http = response.response()
        if response.isForMainFrame() and getattr(http, "statusCode", lambda: 200)() >= 400:
            decide(W.WKNavigationResponsePolicyCancel)
            self.viewer_failed(view)
            return
        decide(W.WKNavigationResponsePolicyAllow)

    def webView_didFinishNavigation_(self, view, nav):
        if view == self.viewer:
            self.viewer_ready = True
            self.notice("Viewer open")
            self.fetch_buttons(view)
            if self.dashboard.showing(self):
                self.view.window().makeFirstResponder_(view)

    @objc.python_method
    def fetch_buttons(self, viewer):
        link, expires = self.link, self.deadline

        def finish(buttons, error):
            if self.link is not link or self.viewer is not viewer or self.disposed:
                return
            self.clear_buttons()
            if error:
                self.notice("Controls unavailable")
            else:
                self.buttons = buttons
                for op, (title, symbol, _) in BUTTON_STYLE.items():
                    if op not in buttons.offered:
                        continue
                    item = session_button(self.view, title, self, "phoneAction:")
                    item.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
                    item.setToolTip_(title)
                    item.setAccessibilityLabel_(title)
                    self.actions[op] = item
            self.layout()
            self.tile.update(self, self.dashboard.current is self)
        background(lambda: link.buttons(expires), finish)

    @objc.python_method
    def clear_buttons(self):
        self.buttons = None
        self.sending = False
        for item in self.actions.values():
            item.removeFromSuperview()
        self.actions.clear()

    def phoneAction_(self, sender):
        op = next((key for key, button in self.actions.items() if sender == button), None)
        if op and self.dashboard.showing(self):
            self.run_action(op, sender)

    @objc.python_method
    def actions_visible(self):
        return self.dashboard.showing(self) or self.dashboard.tools.active(self)

    @objc.python_method
    def run_action(self, op, sender):
        if op not in self.actions or not self.actions_visible() or self.sending:
            return
        buttons = self.buttons
        if op != "device.rotate":
            self.press(buttons, op)
            return
        menu = A.NSMenu.new()
        for direction in api.ORIENTATIONS:
            name = direction.replace("_", " ").title()
            item = menu.addItemWithTitle_action_keyEquivalent_(name + "…", "rotatePhone:", "")
            item.setTarget_(self)
            item.setRepresentedObject_((buttons, direction))
        menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, 36), sender)

    def rotatePhone_(self, sender):
        buttons, direction = sender.representedObject()
        if buttons is self.buttons and self.actions_visible():
            confirm(self.view.window(), "Rotate this phone?",
                    "This can change Orientation Lock in Settings and take a couple of minutes.",
                    "Rotate", lambda: self.press(buttons, "device.rotate", direction))

    @objc.python_method
    def press(self, buttons, op, direction=None, *, from_card=False):
        visible = (op == "nav.home" and self.dashboard.in_grid and self.dashboard.selected(self)
                   and self.tile.home_target is buttons) if from_card else self.actions_visible()
        if (not buttons or buttons is not self.buttons or op not in self.actions or self.sending
                or self.disposed or self.finished or self.changing or not self.viewer
                or not visible or self.view.window().attachedSheet()):
            return
        self.sending = True
        for item in self.actions.values():
            item.setEnabled_(False)
        self.notice("Rotating…" if op == "device.rotate" else "Sending…")

        def finish(result, error):
            if buttons is not self.buttons:
                return
            self.sending = False
            for item in self.actions.values():
                item.setEnabled_(True)
            if error:
                if getattr(error, "body", {}).get("unsupported"):
                    self.actions.pop(op).removeFromSuperview()
                    self.layout()
                self.notice(str(error) if isinstance(error, api.Problem) else "Action unconfirmed")
                return
            self.notice("Viewer open")
            if op == "screen.capture" and self.actions_visible():
                self.save_capture(result)
        background(lambda: buttons.press(op, direction), finish)

    @objc.python_method
    def save_capture(self, png):
        window = self.view.window()
        if window.attachedSheet():
            return
        panel = A.NSSavePanel.savePanel()
        panel.setNameFieldStringValue_(time.strftime("Screenshot %Y-%m-%d at %H.%M.%S.png"))
        panel.setAllowedFileTypes_(["png"])
        buttons = self.buttons

        def save(choice):
            if choice == A.NSModalResponseOK and buttons is self.buttons:
                data = F.NSData.dataWithBytes_length_(png, len(png))
                if not data.writeToURL_atomically_(panel.URL(), True):
                    self.notice("Couldn’t save screenshot")
        panel.beginSheetModalForWindow_completionHandler_(window, save)

    @objc.python_method
    def layout_buttons(self, width):
        # Keep Home in the local phone's position. Collapse trailing labels
        # into accessible symbols only when the window is too narrow.
        sizes = {op: BUTTON_STYLE[op][2] for op in self.actions}
        for op in reversed(sizes):
            if sum(sizes.values()) + 7 * (len(sizes) - 1) <= width:
                break
            sizes[op] = 32
        x = 16
        for op, item in self.actions.items():
            item.setImagePosition_(A.NSImageOnly if sizes[op] == 32 else A.NSNoImage)
            item.setFrame_(((x, 10), (sizes[op], 32)))
            x += sizes[op] + 7

    def webView_didFailProvisionalNavigation_withError_(self, view, nav, error):
        self.viewer_failed(view)

    def webView_didFailNavigation_withError_(self, view, nav, error):
        self.viewer_failed(view)

    def webViewWebContentProcessDidTerminate_(self, view):
        self.viewer_failed(view)

    @objc.python_method
    def viewer_failed(self, view):
        if self.viewer == view:
            self.unload()
            self.notice("Viewer unavailable. The session may still be running.", retry=True)

    def reconnect_(self, sender):
        if self.disposed or self.changing or (self.busy and not self.viewer):
            return
        if self.dashboard.in_grid:
            self.dashboard.show(self)
        if not self.finished:
            self.unload()
            self.notice("Reconnecting…")
            self.poll()
            return

        # An ended session cannot be revived. Look up the same assigned
        # phone again in case the CLI already started a replacement.
        link = self.link
        self.changing = True
        self.notice("Checking session…")

        def checked(result, error):
            if self.disposed or self.link is not link:
                return
            self.changing = False
            if error:
                self.ended(api.explain(error))
                return
            phones, minutes = result
            matches = [p for p in phones if p.key == link.phone.key
                       and (not p.temporary or not p.sid or p.sid == link.sid)]
            if len(matches) != 1 or not matches[0].available:
                self.ended("Phone unavailable. Open + and refresh.")
                return
            phone = matches[0]
            self.ended()
            if not self.dashboard.selected(self) or self.view.window().attachedSheet():
                return
            if phone.sid:
                self.dashboard.open_cloud(phone, None)
            else:
                confirm_start(self.view.window(), phone, minutes,
                              lambda: self.dashboard.open_cloud(phone, minutes))
        background(api.catalog, checked)

    def endSession_(self, sender):
        if self.finished or self.changing or not self.link.sid:
            return
        link = self.link

        def stop():
            if self.disposed or link is not self.link or self.finished:
                return
            self.changing = self.finished = True
            self.unload()
            self.notice("Ending session…")

            def finish(_, error):
                if self.disposed or self.link is not link:
                    return
                self.changing = self.busy = False
                if error:
                    self.finished = False
                    self.notice("End unconfirmed. Open + and refresh or try again.", retry=True)
                else:
                    self.ended()
            background(link.end, finish)
        ending(self.view.window(), link.phone, stop, sid=link.sid)

    @objc.python_method
    def position_message(self):
        self.name.setHidden_(self.viewer is not None)
        self.message.setHidden_(self.viewer is not None)
        w, h = self.view.bounds().size
        if w < 48 or self.viewer:
            return
        width = w - 48
        lines = self.message.cell().cellSizeForBounds_(((0, 0), (width, 140))).height + 3
        middle = (h + 44) / 2
        space = -44 if self.retry.isHidden() else 60
        top = round(middle + (36 + lines + space) / 2)
        self.spinner.setFrame_(((w / 2 - 14, top + 16), (28, 28)))
        self.name.setFrame_(((24, top - 28), (width, 28)))
        self.message.setFrame_(((24, top - 36 - lines), (width, lines)))
        self.retry.setFrame_(((w / 2 - 72, top - 96 - lines), (144, 40)))

    @objc.python_method
    def layout(self):
        w, h = self.view.bounds().size
        footer = 88 if self.actions else 44
        y = footer - 40 if self.actions else 6
        self.divider.setHidden_(not self.viewer)
        self.divider.setFrame_(((0, footer - 1), (w, 2)))
        self.status.setFrame_(((16, y + 7), (w - (178 if self.viewer else 72), 18)))
        self.refresh.setFrame_(((w - 154, y), (98, 32)))
        self.stop.setFrame_(((w - 44, y), (32, 32)))
        self.layout_buttons(w - 32)
        self.position_message()
        if self.viewer:
            grid = self.dashboard.in_grid
            parent = self.tile.card if grid else self.view
            if self.viewer.superview() != parent:
                parent.addSubview_(self.viewer)
            width, height = parent.bounds().size
            self.viewer.setFrame_(((10, 36), (width - 20, height - 84)) if grid
                                  else ((0, footer), (w, h - footer)))

    @objc.python_method
    def unload(self):
        self.viewer_ready = False
        self.clear_buttons()
        if self.viewer:
            self.viewer.setNavigationDelegate_(None)
            self.viewer.stopLoading()
            # Stop the page's streaming sockets even if WebKit retains the view.
            self.viewer.loadHTMLString_baseURL_("", None)
            self.viewer.removeFromSuperview()
            self.viewer = None
            self.layout()
        self.message.setHidden_(False)

    @objc.python_method
    def ended(self, text="Session ended"):
        self.finished = True
        self.changing = self.busy = False
        if self.timer:
            self.timer.invalidate()
            self.timer = None
        self.unload()
        self.notice(text, retry=True)

    @objc.python_method
    def shutdown(self):
        self.disposed = True
        self.spinner.stopAnimation_(None)
        if self.timer:
            self.timer.invalidate()
            self.timer = None
        self.unload()
