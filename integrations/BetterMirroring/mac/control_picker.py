"""An optional, one-session Bluetooth target. AirPlay never uses this selection."""
from collections import Counter
import time

import AppKit as A
import CoreBluetooth as CB
import Foundation as F
import objc

from existing import ExistingLink, paired_names


CONTROL_MENU = "Paired Devices…"
CONTROL_HINT = "Choose a previously paired iPhone for Bluetooth control. This doesn’t change AirPlay video."


class ControlPicker(F.NSObject):
    link = selection = timer = None
    anchor = completion = None
    searching_name = False
    sheet = None
    saved_key = ""
    saved_choices = None
    assigned_to = None
    listen = None

    @objc.python_method
    def build(self, button, hint):
        self.button, self.hint = button, hint
        button.setAccessibilityRole_(A.NSAccessibilityPopUpButtonRole)
        button.setAccessibilityLabel_("Bluetooth control")
        button.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("chevron.down", None))
        button.setImagePosition_(A.NSImageRight)
        button.setImageHugsTitle_(True)
        button.cell().setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.refresh()

    @objc.python_method
    def refresh(self):
        name = self.selection[0] if self.selection else CONTROL_MENU
        self.button.setTitle_(name)
        self.button.setAccessibilityValue_(name)
        self.button.setToolTip_(f"Bluetooth control only · {name}. AirPlay video is selected separately."
                                if self.selection else CONTROL_HINT)
        self.hint.setStringValue_("Verify this phone after you start mirroring." if self.selection
                                  else "Optional. Pair a new iPhone after connecting.")

    @objc.python_method
    def reset(self):
        sheet, self.sheet = self.sheet, None
        if sheet and sheet.sheetParent():
            sheet.sheetParent().endSheet_returnCode_(sheet, A.NSAlertSecondButtonReturn)
        if self.timer:
            self.timer.invalidate()
            self.timer = None
        if self.link:
            self.link.stop()
        self.link = self.selection = None
        self.anchor = self.completion = None
        self.saved_key = ""
        self.listen = None
        self.searching_name = False
        self.refresh()

    @objc.python_method
    def present(self, anchor, completion, saved_key="", listen=None):
        self.open_(anchor)
        if self.timer:
            self.anchor, self.completion = anchor, completion
            self.saved_key, self.listen = saved_key, listen
            anchor.setTitle_("Cancel search")

    def open_(self, sender):
        # Only an explicit click may ask for Bluetooth access. No HID service,
        # connection request or nearby scan just for opening the menu.
        if self.timer:
            self.reset()
            return
        if not self.link or self.link.failure:
            self.reset()
            self.link = ExistingLink.new()
            self.link.start()
        self.link.check_at = 0
        self.wait_for_results()

    @objc.python_method
    def wait_for_results(self):
        self.timeout = time.monotonic() + 10
        self.button.setTitle_("Cancel search")
        self.hint.setStringValue_("Looking nearby for 8 seconds…" if self.link.scanning
                                  else "Checking Bluetooth connections…")
        self.timer = F.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            .1, self, "poll:", None, True)

    def poll_(self, timer):
        if not self.link or timer != self.timer:
            return
        link = self.link
        now = time.monotonic()
        link.check(now)
        if not link.scanning and link.waiting_for_permission(now):
            self.hint.setStringValue_("Allow Bluetooth access on your Mac.")
            self.timeout = now + 10
            return
        if not link.failure and (link.scanning or link.manager.state() == CB.CBManagerStateUnknown):
            if now < self.timeout:
                if not link.scanning and now > self.timeout - 9:
                    self.hint.setStringValue_("Allow Bluetooth access if your Mac asks.")
                return
            link.failure = "Bluetooth did not respond."
        self.timer.invalidate()
        self.timer = None
        self.refresh()
        anchor = self.anchor or self.button
        window = anchor.window()
        if window and window.isKeyWindow() and not window.attachedSheet() and not anchor.isHiddenOrHasHiddenAncestor():
            menu = self.menu()
            menu.popUpMenuPositioningItem_atLocation_inView_(
                None, (0, anchor.bounds().size.height + 4), anchor)
        if self.searching_name:
            return
        self.finish()

    @objc.python_method
    def finish(self):
        if not self.timer and self.completion:
            done = self.completion
            selected = bool(self.selection)
            done(self.take(), selected)
        elif not self.timer and not self.selection:
            self.reset()

    def findSaved_(self, sender):
        if self.link:
            self.selection = None
            self.link.find_saved(phones_only=True)
            if self.link.scanning:
                self.wait_for_results()
            else:
                self.hint.setStringValue_("No uniquely named saved phones found.")

    def findByName_(self, sender):
        link = self.link
        if not link:
            return
        window = (self.anchor or self.button).window()
        alert = A.NSAlert.new()
        alert.setMessageText_("Find your iPhone nearby")
        alert.setInformativeText_(
            "Unlock the iPhone and turn on Bluetooth. Enter its exact name from Settings → General → About → Name. "
            "After the eight-second search, choose only your phone. A name alone can’t verify identity.\n\n"
            "For a new phone, click Pair for Control and follow the AssistiveTouch steps.")
        field = A.NSTextField.alloc().initWithFrame_(((0, 0), (290, 26)))
        field.setPlaceholderString_("iPhone name")
        field.setAccessibilityLabel_("iPhone Bluetooth name")
        alert.setAccessoryView_(field)
        alert.addButtonWithTitle_("Search")
        alert.addButtonWithTitle_("Cancel")
        self.searching_name = True
        self.selection = None

        def search(result):
            if self.link is not link or self.sheet is None:
                return
            self.sheet = None
            self.searching_name = False
            name = field.stringValue().strip()
            if name and result == A.NSAlertFirstButtonReturn:
                link.find_saved(query=name)
                if link.scanning:
                    self.wait_for_results()
                    return
            self.finish()

        self.sheet = alert.window()
        alert.beginSheetModalForWindow_completionHandler_(window, search)
        alert.window().makeFirstResponder_(field)

    @objc.python_method
    def menu(self):
        menu = A.NSMenu.new()
        menu.setAutoenablesItems_(False)

        def item(text, action=None):
            entry = menu.addItemWithTitle_action_keyEquivalent_(text, action, "")
            entry.setTarget_(self)
            entry.setEnabled_(bool(action))
            return entry

        item("Choose a paired iPhone for control only")
        default = item("Choose later", "selectTarget:")
        default.setState_(A.NSControlStateValueOff if self.selection else A.NSControlStateValueOn)
        menu.addItem_(A.NSMenuItem.separatorItem())
        link = self.link
        if link.failure or link.manager.state() != CB.CBManagerStatePoweredOn:
            item("Bluetooth unavailable")
            item("Turn on Bluetooth and allow BetterMirroring in")
            item("System Settings → Privacy & Security → Bluetooth")
            return menu
        profiles = self.saved_choices() if self.saved_choices else {}
        if self.saved_key:
            profiles = {self.saved_key: profiles.get(self.saved_key, "")}
        offered = set()
        if profiles and not link.nearby:
            item("Saved for control · availability unknown")
            for key, label in profiles.items():
                peer = link.saved_peer(key)
                if not peer:
                    item(f"{label or 'Saved phone'} unavailable. Unlock the iPhone.")
                    continue
                offered.add(key)
                name = peer.name().strip()
                title = f"{label} · {name}" if label and label != name else name
                option = item(f"{title}  (…{key[-6:]})", "selectTarget:")
                option.setRepresentedObject_((name, peer, key))
                if self.selection and self.selection[1].identifier() == peer.identifier():
                    option.setState_(A.NSControlStateValueOn)
            menu.addItem_(A.NSMenuItem.separatorItem())
        # Don't require "iPhone" in the name or a classic Bluetooth pairing.
        # Filter known accessories, but include unclassified live BLE links.
        saved = paired_names(phones_only=True)
        accessories = paired_names() - saved
        candidates = [(name, peer) for name, peer in link.candidates
                      if name.casefold() not in accessories]
        counts = Counter(name.casefold() for name, _ in candidates)
        visible = [(name, peer) for name, peer in candidates if str(peer.identifier()) not in offered]
        if visible:
            item("Nearby name matches" if link.nearby else "Connected Bluetooth devices")
        elif not offered:
            item("No nearby match. Keep iPhone unlocked." if link.nearby else "No connected devices found")
        for name, peer in visible:
            owner = self.assigned_to and self.assigned_to(str(peer.identifier()))
            if owner:
                item(f"{name} · In use on {owner}")
                continue
            if counts[name.casefold()] != 1:
                item(f"{name} (duplicate name)")
                continue
            option = item(name, "selectTarget:")
            option.setRepresentedObject_((name, peer, link.nearby))
            if self.selection and self.selection[1].identifier() == peer.identifier():
                option.setState_(A.NSControlStateValueOn)
        menu.addItem_(A.NSMenuItem.separatorItem())
        item("Find by iPhone name…", "findByName:")
        if saved:
            item("Find saved phones…", "findSaved:")
        item("Refresh connections", "refreshList:")
        if self.listen:
            item("Listen for a paired iPhone…", "listenForPhone:")
        return menu

    def listenForPhone_(self, sender):
        listen = self.listen
        self.reset()
        if listen:
            listen()

    def refreshList_(self, sender):
        if self.link:
            self.selection = None
            self.link.deadline = self.link.check_at = 0
            self.wait_for_results()

    def selectTarget_(self, sender):
        self.selection = sender.representedObject()
        self.refresh()

    @objc.python_method
    def take(self):
        """Transfer only a revalidated peer to the HID service, or stay view-only."""
        reserved = None
        if self.selection:
            name, peer, source = self.selection
            if name == (peer.name() or "").strip():
                if isinstance(source, str):
                    # A saved item carries its original key, independent of
                    # changes to the menu or the device's display name.
                    valid = (source == self.saved_key if self.saved_key else
                             self.saved_choices and source in self.saved_choices())
                    accepted = valid and self.link.reserve_saved(peer, source)
                else:
                    accepted = self.link.reserve(peer, source)
                if accepted:
                    reserved, self.link = self.link, None
        self.reset()
        return reserved
