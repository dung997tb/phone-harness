"""Named local phone slots. Setup history is distinct from live connections."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import AppKit as A
import objc

from preview_ui import INK, MUTED, POSITIVE, PAPER, ReceiverCard, label, session_button


@dataclass(eq=False)
class Phone:
    label: str = ""
    viewed: bool = False
    subscriber: str = ""
    slot: str = ""

    def title(self, code):
        if self.label:
            return f"{self.label}  ·  {code}" if code else self.label
        return f"Receiver {code}" if code else "New iPhone"


class PhoneBook:
    """Only explicitly saved slots get a file. No AirPlay identifiers or credentials."""
    def __init__(self, path=None):
        self.path = path or Path.home() / "Library/Application Support/BetterMirroring/devices.json"
        self.saved = {}
        self.error = ""
        try:
            rows = json.loads(self.path.read_text())
            for row in rows:
                key, name = row["slot"], row["label"]
                if (not isinstance(key, str) or len(key) != 12 or not key.isalnum()
                        or not isinstance(name, str) or not name.strip() or key in self.saved
                        or not isinstance(row["viewed"], bool) or not isinstance(row["subscriber"], str)):
                    raise ValueError
                self.saved[key] = Phone(name, row["viewed"], row["subscriber"], key)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.saved.clear()
            self.error = "Couldn’t load Devices. The saved list was left untouched."

    def write(self):
        if self.error:
            return False
        rows = [dict(slot=p.slot, label=p.label, viewed=p.viewed, subscriber=p.subscriber)
                for p in self.saved.values()]
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as temp:
                try:
                    json.dump(rows, temp)
                    temp.close()
                    os.replace(temp.name, self.path)
                finally:
                    Path(temp.name).unlink(missing_ok=True)
            return True
        except OSError:
            self.error = "Couldn’t save Devices. Changes will last until you quit."
            return False

    def save(self, phone, name):
        name = name.strip()
        if (not name or len(name) > 40 or not name.isprintable() or
                any(p.label.casefold() == name.casefold() for p in self.saved.values())):
            return False
        phone.label = name
        phone.slot = uuid4().hex[:12]
        self.saved[phone.slot] = phone
        self.write()
        return True

    def remove(self, phone):
        self.saved.pop(phone.slot, None)
        self.write()


def states(phone, pane):
    """History comes from observed video and confirmed input, never a matching name."""
    session = pane.session if pane else None
    live = bool(session and not session.stopping and pane.last and session.screen.usable())
    viewing = "Live" if live else "Waiting" if session and not session.stopping else "Offline"
    control = "Linking" if pane and pane.lookup else "Off"
    if session and not session.stopping and pane.device:
        if live and pane.controls and pane.controls.valid():
            control = "On"
        elif pane.device.ready():
            control = "Confirm" if live else "Ready"
        elif pane.stalled:
            control = "Needs help"
        else:
            control = "Pairing" if pane.device.pairing else "Linking"
    return ("Set up" if phone.viewed else "Not set up", viewing,
            "Set up" if phone.subscriber else "Not set up", control)


class ListDocument(A.NSView):
    def isFlipped(self):
        return True


def line(parent, text, x, y, w, size=13, color=INK, bold=False):
    field = label(parent, size, A.NSFontWeightSemibold if bold else A.NSFontWeightRegular, color)
    field.setAlignment_(A.NSTextAlignmentLeft)
    field.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
    field.setStringValue_(text)
    field.setToolTip_(text)
    field.setFrame_(((x, y), (w, 21)))
    return field


def active_phones(board):
    return {p.pending_phone or p.phone: p for p in board.panes if p.session}


class Devices(A.NSView):
    """A scrollable list of saved phones plus unsaved receiver tabs."""
    @objc.python_method
    def build(self, board):
        self.board = board
        self.title = line(self, "Devices", 0, 0, 180, 23, bold=True)
        self.help = label(self, 13, color=MUTED)
        self.help.setAlignment_(A.NSTextAlignmentLeft)
        self.done = session_button(self, "Done", self, "done:")
        self.add = session_button(self, "Connect", self, "add:")
        self.add.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("plus", None))
        self.add.setImagePosition_(A.NSImageLeft)
        self.add.setImageHugsTitle_(True)
        self.scroll = A.NSScrollView.new()
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.scroll.setDrawsBackground_(False)
        self.document = ListDocument.new()
        self.scroll.setDocumentView_(self.document)
        self.addSubview_(self.scroll)
        self.rows = {}
        self.snapshot = None
        self.setHidden_(True)
        board.root.addSubview_(self)

    def drawRect_(self, rect):
        PAPER.setFill()
        A.NSRectFill(rect)

    @objc.python_method
    def refresh(self):
        if self.isHidden():
            return
        board = self.board
        w, h = board.root.bounds().size
        self.setFrame_(board.root.bounds())
        width = min(w - 32, 550)
        x = round((w - width) / 2)
        self.title.setFrame_(((x, h - 52), (width - 200, 32)))
        self.done.setFrame_(((x + width - 66, h - 51), (66, 32)))
        self.add.setFrame_(((x + width - 195, h - 51), (120, 32)))
        self.help.setFrame_(((x, h - 107), (width, 43)))
        self.help.setStringValue_(board.book.error or
            "Setup shows what has worked. Now shows current connections. Verify each phone before using control.")
        self.scroll.setFrame_(((x, 12), (width, h - 125)))
        items = active_phones(board)
        for phone in board.book.saved.values():
            items.setdefault(phone, None)
        data = []
        for phone, pane in items.items():
            code = pane.session.name.split()[-1] if pane and pane.session else ""
            title = f"{code} · Check {phone.label}" if pane and pane.pending_phone else phone.title(code)
            data.append((phone, pane, title, bool(phone.slot), bool(code), states(phone, pane)))
        snapshot = (w, h, data)
        if snapshot == self.snapshot:
            return
        self.snapshot = snapshot
        for child in list(self.document.subviews()):
            child.removeFromSuperview()
        self.rows = {}
        self.document.setFrameSize_((width, max(h - 125, 154 * len(data))))
        width = self.scroll.contentSize().width
        self.document.setFrameSize_((width, max(h - 125, 154 * len(data))))
        if not data:
            line(self.document, "No phones yet", 4, 20, width - 8, 16, bold=True)
            line(self.document, "Connect your iPhone, then click Save Phone.", 4, 50, width - 8, 13, MUTED)
        for i, (phone, pane, title, saved, running, status) in enumerate(data):
            card = ReceiverCard.alloc().initWithFrame_(((0, i * 154), (width, 143)))
            self.document.addSubview_(card)
            action = "Open" if running else "Reconnect" if phone.viewed else "Set up"
            enter = session_button(card, action, self, "open:")
            enter.setFrame_(((width - 110, 99), (96, 32)))
            enter.setAccessibilityLabel_(f"{action} {title}")
            if action == "Reconnect" and phone.subscriber:
                enter.setToolTip_("Start a receiver and reconnect this phone for Bluetooth control. Verify before controlling.")
            self.rows[enter] = (phone, pane)
            line(card, title, 15, 105, width - 132, 15, bold=True)
            if (not saved and phone.viewed) or (saved and not running):
                edit = session_button(card, "Remove" if saved else "Save Phone", self, "edit:")
                edit.setFrame_(((12, 66), (86, 27)))
                edit.setAccessibilityLabel_(f"{edit.title()} {title}")
                self.rows[edit] = (phone, pane)
            now = round(width * .67)
            for heading, left in (("Setup", 117), ("Now", now)):
                line(card, heading, left, 68, 80, 12, MUTED, True)
            for name, y, setup, state in (("Viewing", 39, *status[:2]), ("Control", 12, *status[2:])):
                line(card, name, 16, y, 90, bold=True)
                line(card, setup, 117, y, now - 121, color=INK if setup == "Set up" else MUTED)
                line(card, state, now, y, width - now - 8, color=POSITIVE if state in ("Live", "On") else MUTED,
                     bold=state in ("Live", "On"))

    def done_(self, sender):
        self.board.show(self.board.current)

    def add_(self, sender):
        pane = self.board.blank_tab()
        self.board.show(pane)
        pane.startSession_(None)

    def open_(self, sender):
        self.open_phone(*self.rows[sender])

    @objc.python_method
    def open_phone(self, phone, pane):
        if not pane:
            pane = self.board.blank_tab()
        self.board.show(pane)
        if not pane.session:
            pane.reconnect(phone)

    def edit_(self, sender):
        phone, pane = self.rows[sender]
        self.edit_phone(phone, pane)

    @objc.python_method
    def edit_phone(self, phone, pane):
        if not phone.slot and not phone.viewed:
            return
        alert = A.NSAlert.new()
        if phone.slot:
            alert.setMessageText_(f"Remove {phone.label} from Devices?")
            alert.setInformativeText_("This removes local setup history only. Bluetooth pairings are unchanged.")
            alert.addButtonWithTitle_("Remove")
        else:
            code = pane.session.name.split()[-1]
            alert.setMessageText_(f"Save the iPhone on {code}")
            guide = ("Viewing and confirmed Bluetooth control will be saved." if phone.subscriber else
                     "Viewing is ready. You can set up control later in this phone’s tab.")
            alert.setInformativeText_(guide + "\n\nGive this phone a unique label. When you reconnect, "
                                      "verify the receiver on your iPhone before enabling control.")
            field = A.NSTextField.alloc().initWithFrame_(((0, 0), (280, 26)))
            field.setPlaceholderString_("Phone label")
            field.setAccessibilityLabel_("Phone label")
            alert.setAccessoryView_(field)
            alert.addButtonWithTitle_("Save Phone")
        alert.addButtonWithTitle_("Cancel")

        def finish(result):
            if result != A.NSAlertFirstButtonReturn:
                return
            if phone.slot:
                if pane and pane.session:
                    return
                self.board.book.remove(phone)
                if pane:
                    pane.phone = Phone()
            elif not self.board.book.save(phone, field.stringValue()):
                if self.isHidden():
                    self.board.devices_(None)
                self.help.setStringValue_("Use a unique label of 1 to 40 characters, then try Save Phone again.")
                return
            if pane:
                pane.last_state = None
            self.board.layout()

        if self.isHidden() and pane:
            pane.prompt(alert, finish)
        else:
            alert.beginSheetModalForWindow_completionHandler_(self.window(), finish)
        if not phone.slot:
            alert.window().makeFirstResponder_(field)
