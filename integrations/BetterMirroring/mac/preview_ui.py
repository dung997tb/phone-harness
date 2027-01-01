"""BetterMirroring welcome screen, preferences and illustrated setup guide."""
from pathlib import Path
from xml.sax.saxutils import escape

import AppKit as A
import Foundation as F
import objc

from control_picker import CONTROL_MENU, ControlPicker
from session import APP_NAME
import cloud_client


PAIRING_TIP = "AssistiveTouch → Devices → Bluetooth Devices"
PAIRING_PATH = "Settings → Accessibility → Touch → " + PAIRING_TIP
ZOOM_PATH = "Settings → Accessibility → Zoom"
ZOOM_REQUIRED = "Taps and swipes require Zoom on at 1×."
PAIRING_SAFETY = "Confirm only matching Bluetooth codes. Cancel if either code is missing or different."
BLUETOOTH_ART = "Tap your Mac under Bluetooth Devices in AssistiveTouch"
ZOOM_ART = "Zoom enabled at 1×. Double-tap with three fingers to return to 1×."
APPEARANCES = ("System", "Light", "Dark")
NATIVE_THEMES = (None, A.NSAppearanceNameAqua, A.NSAppearanceNameDarkAqua)


def appearance_index():
    value = F.NSUserDefaults.standardUserDefaults().stringForKey_("BetterMirroringAppearance")
    return APPEARANCES.index(value) if value in APPEARANCES else 0


def apply_appearance(index):
    name = NATIVE_THEMES[index]
    # A nil override keeps all windows and sheets following changes in macOS.
    A.NSApp.setAppearance_(A.NSAppearance.appearanceNamed_(name) if name else None)


def rgb(hex_value):
    return A.NSColor.colorWithSRGBRed_green_blue_alpha_(
        *(int(hex_value[i:i+2], 16) / 255 for i in (0, 2, 4)), 1)


def dark(appearance):
    return appearance.bestMatchFromAppearancesWithNames_(NATIVE_THEMES[1:]) == A.NSAppearanceNameDarkAqua


def color(day, night):
    light_color, dark_color = rgb(day), rgb(night)
    return A.NSColor.colorWithName_dynamicProvider_(
        None, lambda appearance: dark_color if dark(appearance) else light_color)


# Launch paper/ink and Phone Cloud's light and dark UI colors. Use the
# website's higher-contrast muted text on tinted cards.
PAPER = color("f6f7f1", "191c19")
INK = color("20231e", "e5e9df")
MUTED = color("64695f", "9da598")
GRID = color("eaebe5", "242824")
LINE = color("c7cbc0", "42483e")
SOFT = color("eceee6", "252a24")
SURFACE = color("f0f2eb", "20241f")
BODY = color("42473f", "c7cbc0")
POSITIVE = color("42694f", "a5c5aa")
POSITIVE_SOFT = color("e5ede4", "25342a")
DANGER = color("924c43", "eaa49b")
BRAND = rgb("ff4438")
# Launch's screen illustrations supply the blue and green accents.
CLOUD = color("2f66c9", "6f9df3")
EXPAND = color("3a8460", "8fc493")


def label(view, size, weight=A.NSFontWeightRegular, color=INK):
    item = A.NSTextField.labelWithString_("")
    item.setFont_(A.NSFont.systemFontOfSize_weight_(size, weight))
    item.setTextColor_(color)
    item.setAlignment_(A.NSTextAlignmentCenter)
    item.setLineBreakMode_(A.NSLineBreakByWordWrapping)
    view.addSubview_(item)
    return item


def button(view, title, target, action):
    item = A.NSButton.buttonWithTitle_target_action_(title, target, action)
    view.addSubview_(item)
    return item


def icon(view, owner, action, symbol, title):
    item = button(view, "", owner, action)
    item.setBordered_(False)
    item.setImagePosition_(A.NSImageOnly)
    item.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
    item.setContentTintColor_(INK)
    item.setAccessibilityLabel_(title)
    item.setToolTip_(title)
    return item


def button_shape(bounds):
    """Use the same soft corners at every button height, inset for a one-point stroke."""
    (x, y), (w, h) = A.NSInsetRect(bounds, .5, .5)
    right, bottom = x + w, y + h
    radius = min(w, h) * .4
    # Longer tangent handles than a circular arc give the corners a squircle profile.
    inset = radius / 3
    path = A.NSBezierPath.bezierPath()
    path.moveToPoint_((x + radius, y))
    path.lineToPoint_((right - radius, y))
    path.curveToPoint_controlPoint1_controlPoint2_((right, y + radius), (right - inset, y), (right, y + inset))
    path.lineToPoint_((right, bottom - radius))
    path.curveToPoint_controlPoint1_controlPoint2_(
        (right - radius, bottom), (right, bottom - inset), (right - inset, bottom))
    path.lineToPoint_((x + radius, bottom))
    path.curveToPoint_controlPoint1_controlPoint2_((x, bottom - radius), (x + inset, bottom), (x, bottom - inset))
    path.lineToPoint_((x, y + radius))
    path.curveToPoint_controlPoint1_controlPoint2_((x + radius, y), (x, y + inset), (x + inset, y))
    path.closePath()
    return path


class SessionButton(A.NSButton):
    """Keep native button actions and keyboard focus with Phone Cloud's primary and outline styles."""
    tracking = None
    primary = False
    brand = False
    destructive = False
    plain = False
    tint = None

    def updateTrackingAreas(self):
        objc.super(SessionButton, self).updateTrackingAreas()
        if self.tracking:
            self.removeTrackingArea_(self.tracking)
        self.tracking = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            A.NSZeroRect, A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveInKeyWindow |
            A.NSTrackingInVisibleRect, self, None)
        self.addTrackingArea_(self.tracking)

    def mouseEntered_(self, event):
        self.restyle(True)

    def mouseExited_(self, event):
        self.restyle(False)

    @objc.python_method
    def restyle(self, hover):
        self.hover = hover and self.isEnabled()
        tint = (POSITIVE if self.hover else PAPER) if self.primary else self.tint or INK
        self.setContentTintColor_(rgb("20231e") if self.brand else DANGER if self.destructive else tint)
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        if self.plain:
            objc.super(SessionButton, self).drawRect_(rect)
            return
        # Resolve dynamic colors when drawing, including macOS appearance changes.
        if self.brand:
            bg = border = rgb("ff665b") if self.hover else BRAND
        elif self.primary:
            bg, border = (POSITIVE_SOFT, POSITIVE) if self.hover else (POSITIVE, POSITIVE)
        else:
            bg, border = (SOFT, INK) if self.hover else (PAPER, LINE)
        shape = button_shape(self.bounds())
        bg.setFill()
        shape.fill()
        border.setStroke()
        shape.stroke()
        shape.addClip()
        objc.super(SessionButton, self).drawRect_(rect)

    def drawFocusRingMask(self):
        button_shape(self.bounds()).fill()


def session_button(view, title, target, action, primary=False):
    item = SessionButton.buttonWithTitle_target_action_(title, target, action)
    item.primary = primary
    item.setBordered_(False)
    item.setFont_(A.NSFont.fontWithName_size_("ArialMT", 14 if primary else 13)
                  or A.NSFont.systemFontOfSize_(13))
    item.restyle(False)
    view.addSubview_(item)
    return item


def artwork(name, receiver=None, *, mac=None):
    svg = (Path(__file__).parent / "artwork" / (name + ".svg")).read_text(encoding="utf-8")
    if receiver:
        svg = svg.replace("BetterMirroring XXXX", escape(receiver))
    if name == "bluetooth" and mac:
        title = mac if len(mac) <= 22 else mac[:21] + "…"
        svg = svg.replace("MacBook Pro", escape(title))
    image = A.NSImage.alloc().initWithData_(svg.encode("utf-8"))
    if image is None:
        raise ValueError(f"Could not load {name} artwork")
    return image


def illustration(view, name, frame, description, receiver=None, *, mac=None):
    item = A.NSImageView.alloc().initWithFrame_(frame)
    item.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
    item.setImage_(artwork(name, receiver, mac=mac))
    item.setAccessibilityLabel_(description)
    view.addSubview_(item)
    return item


class Paper(A.NSView):
    def drawRect_(self, rect):
        PAPER.setFill()
        A.NSRectFill(rect)
        w, h = self.bounds().size
        GRID.setFill()
        for x in range(int(w / 2) % 40, int(w), 40):
            A.NSRectFill(((x, 0), (.5, h)))
        for y in range(int(h) % 40, int(h), 40):
            A.NSRectFill(((0, y), (w, .5)))


class ReceiverCard(A.NSView):
    muted = False

    def drawRect_(self, rect):
        path = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            A.NSInsetRect(self.bounds(), .5, .5), 16, 16)
        (SOFT if self.muted else SURFACE).setFill()
        path.fill()
        LINE.setStroke()
        path.stroke()


class Welcome(Paper):
    @objc.python_method
    def build(self, owner):
        self.card = A.NSView.alloc().initWithFrame_(((0, 0), (360, 300)))
        self.addSubview_(self.card)
        self.mark = illustration(self.card, "phone", ((124, 188), (112, 112)), "Phone Harness")
        self.heading = label(self.card, 32, A.NSFontWeightBold)
        self.heading.setFrame_(((0, 138), (360, 46)))
        self.heading.setStringValue_(owner.window.title())
        self.byline = label(self.card, 16, A.NSFontWeightMedium, MUTED)
        self.byline.setStringValue_("by Phone Harness")
        self.byline.setFrame_(((0, 116), (360, 24)))
        self.start = session_button(self.card, "Connect iPhone", owner, "startSession:", primary=True)
        self.start.setFrame_(((104, 50), (152, 42)))
        self.start.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("airplayvideo", None))
        self.start.setToolTip_("Start an AirPlay receiver, then choose it on the iPhone. Bluetooth control is optional.")
        self.start.setImageHugsTitle_(True)
        self.start.setImagePosition_(A.NSImageRight)
        self.control_row = A.NSView.alloc().initWithFrame_(((20, 24), (320, 64)))
        self.card.addSubview_(self.control_row)
        caption = label(self.control_row, 13, A.NSFontWeightMedium)
        caption.setStringValue_("Bluetooth control")
        caption.setFrame_(((0, 38), (122, 20)))
        self.picker = ControlPicker.new()
        target = session_button(self.control_row, CONTROL_MENU, self.picker, "open:")
        target.setFrame_(((128, 31), (188, 33)))
        target_hint = label(self.control_row, 12, color=MUTED)
        target_hint.setFrame_(((0, 0), (320, 20)))
        self.picker.build(target, target_hint)
        self.detail = label(self.card, 14, color=MUTED)
        self.detail.setFrame_(((2, 0), (356, 41)))
        self.guide = label(self.card, 12, color=MUTED)
        self.guide.setFrame_(((0, 241), (360, 18)))
        self.fields = ReceiverCard.alloc().initWithFrame_(((22, 0), (316, 236)))
        self.card.addSubview_(self.fields)
        for y in (187, 139):
            rule = A.NSBox.alloc().initWithFrame_(((16, y), (284, 2)))
            rule.setBoxType_(A.NSBoxSeparator)
            self.fields.addSubview_(rule)
        self.destination = self.row("Receiver", 202)
        self.code = self.row("AirPlay code", 154)
        self.code.setFont_(A.NSFont.monospacedSystemFontOfSize_weight_(17, A.NSFontWeightSemibold))
        heading = label(self.fields, 13, A.NSFontWeightSemibold)
        heading.setStringValue_("Bluetooth control")
        heading.setAlignment_(A.NSTextAlignmentLeft)
        heading.setFrame_(((17, 107), (176, 20)))
        optional = label(self.fields, 12, color=MUTED)
        optional.setStringValue_("Optional")
        optional.setAlignment_(A.NSTextAlignmentRight)
        optional.setFrame_(((200, 107), (99, 20)))

    @objc.python_method
    def layout_card(self):
        w, h = self.bounds().size
        # Keep the receiver, code and both Bluetooth actions together, even at 382 × 480.
        waiting = not self.fields.isHidden()
        extra = 0 if self.detail.isHidden() else 28
        offset = self.fields.frame().size.height - 88 if waiting else 54 + extra
        compact = waiting and h < 188 + offset
        for item in (self.mark, self.heading, self.byline):
            item.setHidden_(compact)
        if compact:
            self.card.setFrame_(((round((w - 360) / 2), round((h - 260) / 2)), (360, 260)))
            return
        mark_size = max(0, min(112, h - 188 - offset - 32)) if waiting else 112
        height = 188 + offset + mark_size
        self.card.setFrame_(((round((w - 360) / 2), round((h - height) / 2)), (360, height)))
        self.mark.setFrame_(((round((360 - mark_size) / 2), 188 + offset), (mark_size, mark_size)))
        self.heading.setFrameOrigin_((0, 138 + offset))
        self.byline.setFrameOrigin_((0, 116 + offset))
        self.start.setFrameOrigin_((104, 50 + offset))
        self.control_row.setFrameOrigin_((20, 24 + extra))

    @objc.python_method
    def row(self, title, y):
        caption = label(self.fields, 13, color=MUTED)
        caption.setStringValue_(title)
        caption.setAlignment_(A.NSTextAlignmentLeft)
        caption.setFrame_(((17, y), (100, 20)))
        value = label(self.fields, 15, A.NSFontWeightSemibold)
        value.setAlignment_(A.NSTextAlignmentRight)
        value.setFrame_(((116, y - 1), (183, 23)))
        return value

    @objc.python_method
    def show(self, session=None, *, ended=False, error=None):
        ready = bool(session and session.pin and not session.stopping and not session.screen.ended.is_set())
        self.detail.setStringValue_(error or "")
        self.detail.setHidden_(not error)
        self.control_row.setHidden_(session is not None)
        self.fields.setHidden_(not ready)
        self.guide.setHidden_(not ready)
        self.guide.setStringValue_("On iPhone, open Control Center → Screen Mirroring")
        self.destination.setStringValue_(session.name if ready else "")
        self.code.setStringValue_(session.pin if ready else "")
        self.start.setHidden_(ready)
        self.start.setEnabled_(session is None)
        self.start.restyle(False)
        if session:
            self.start.setTitle_("Stopping…" if session.stopping else "Starting…")
        else:
            self.start.setTitle_("Connect" if ended else "Connect iPhone")


class SheetBackground(A.NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        # AppKit's dirty rect can extend beyond a pane into the fixed header.
        PAPER.setFill()
        A.NSRectFill(self.bounds())


def sheet_text(view, copy, x, y, width, size=14, weight=A.NSFontWeightRegular, color=BODY, *, bold=()):
    field = label(view, size, weight, color)
    field.setAlignment_(A.NSTextAlignmentLeft)
    field.setPreferredMaxLayoutWidth_(width)
    field.setFrameOrigin_((x, y))
    set_sheet_text(field, copy, bold)
    return field


def set_sheet_text(field, copy, bold=()):
    width = field.preferredMaxLayoutWidth()
    style = A.NSMutableParagraphStyle.new()
    style.setLineSpacing_(4)
    text = F.NSMutableAttributedString.alloc().initWithString_attributes_(
        copy, {A.NSFontAttributeName: field.font(), A.NSForegroundColorAttributeName: field.textColor(),
               A.NSParagraphStyleAttributeName: style})
    for phrase in bold:
        span = F.NSString.stringWithString_(copy).rangeOfString_(phrase)
        if span.location != F.NSNotFound:
            font = A.NSFont.systemFontOfSize_weight_(field.font().pointSize(), A.NSFontWeightSemibold)
            text.addAttributes_range_({A.NSFontAttributeName: font, A.NSForegroundColorAttributeName: INK}, span)
    field.setAttributedStringValue_(text)
    height = field.cell().cellSizeForBounds_(((0, 0), (width, 2000))).height + 2
    field.setFrameSize_((width, height))


class SetupPage(SheetBackground):
    @objc.python_method
    def text(self, copy, heading=False, *, bold=()):
        width = self.bounds().size.width
        if heading:
            field = sheet_text(self, copy, 0, self.y, width, 17, A.NSFontWeightSemibold, INK)
        else:
            field = sheet_text(self, copy, 0, self.y, width, bold=bold)
        self.y = A.NSMaxY(field.frame()) + (6 if heading else 12)

    @objc.python_method
    def picture(self, name, height, description, receiver=None):
        width = self.bounds().size.width
        height = round(height * width / 340)
        item = illustration(self, name, ((0, self.y), (width, height)), description, receiver)
        self.y += height + 28
        return item

    @objc.python_method
    def build(self, receiver):
        self.y = 24
        self.text("1. Mirror your iPhone", True)
        self.text("Use the same Wi-Fi. Click Connect iPhone on your Mac. Allow local network access if asked.")
        self.text("Unlock your iPhone. Open Control Center → Screen Mirroring. Match the four characters "
                  "in this tab. Enter the AirPlay code if asked.")
        self.mirror = self.picture("mirror", 148, "Screen Mirroring and the receiver for this tab", receiver)
        self.text(f"For viewing only, stop here. Already paired? Click {CONTROL_MENU} and select this iPhone, "
                  "then go to step 3.", bold=(CONTROL_MENU,))
        self.y += 14
        self.text("2. Pair a new iPhone", True)
        self.text("On your Mac, click Pair for Control → Start Pairing. Allow Bluetooth if asked.",
                  bold=("Pair for Control → Start Pairing",))
        self.text(f"On the iPhone you’re pairing, open {PAIRING_PATH}.", bold=(PAIRING_TIP,))
        self.text(f"Tap your Mac’s name. {PAIRING_SAFETY}", bold=("Tap your Mac’s name.",))
        self.picture("bluetooth", 93, BLUETOOTH_ART)
        self.text("3. Turn on Zoom for taps and swipes", True)
        self.text(f"Open {ZOOM_PATH}. Leave Zoom on at 1×. "
                  "If the screen enlarges, double-tap with three fingers.", bold=("Leave Zoom on at 1×.",))
        self.picture("zoom", 104, ZOOM_ART)
        self.text("4. Check the phone", True)
        self.text("Keep the iPhone upright. Check that Screen Mirroring on the selected iPhone shows this "
                  "tab’s receiver. Then click Enable Control below the preview.", bold=("Enable Control",))
        self.text("Click to tap, drag to swipe or type in a text field.")
        self.y += 14
        self.text("Save and reconnect", True)
        self.text("Click Save Phone. Next time, click + and Reconnect to start a receiver and request saved "
                  "Bluetooth control. Select the new receiver on your iPhone and check the phone again.")
        self.text("Choose + → Set up a new iPhone for another receiver. Pair one phone at a time. Stop Control "
                  "frees the target. The power button (Stop Session) resets the tab for any iPhone.")
        self.text("If mirroring drops, choose the same receiver again in Screen Mirroring. "
                  "Check the phone before clicking Enable Control again.")
        self.text("Turn on Grid view to see all phones. Using a phone selects its tab. "
                  "Turn off Grid view to open its tab.", bold=("Grid view",))
        self.y += 14
        self.text("Phone Harness Cloud", True)
        self.text("Use Settings → Account to sign in or out. The CLI shares this login on this Mac. "
                  "Click + to search local and cloud phones. Open a live tab under Already open. "
                  "Choose an iPhone or Android. Saved Android keeps your data. Temporary starts fresh.")
        self.text("Start a session or open a running one. Startup estimates appear when available. "
                  "Click the phone in its tab or grid tile to control it. The tab’s bottom bar shows "
                  "the buttons available for this phone. Reconnect refreshes a running viewer.")
        self.text("Closing a tab or signing out disconnects the viewer. Usage continues until the session expires "
                  "or you end it with the power button. Ending a temporary session discards its data.")
        self.text("Use Reconnect to reuse an ended tab. Choose Settings → Cloud to set the default "
                  "length of new cloud sessions.")
        self.setFrameSize_((self.bounds().size.width, self.y + 14))


class PairingGuide(SheetBackground):
    """Per-receiver instructions that leave macOS free to present the code prompt."""
    width = 372
    restore = None

    @objc.python_method
    def build(self, owner):
        self.session = owner.session
        self.rule = A.NSBox.new()
        self.rule.setBoxType_(A.NSBoxSeparator)
        self.addSubview_(self.rule)
        self.header = sheet_text(self, "Pair for Control", 20, 16, 196, 20, A.NSFontWeightSemibold, INK)
        self.code = sheet_text(self, self.session.name.split()[-1], 222, 20, 68, 14, A.NSFontWeightMedium, MUTED)
        self.code.setAlignment_(A.NSTextAlignmentRight)
        self.close = icon(self, owner, "closeGuide:", "xmark", "Close pairing instructions")
        self.close.setKeyEquivalent_("\x1b")
        self.scroll = A.NSScrollView.new()
        self.scroll.setDrawsBackground_(False)
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setAutohidesScrollers_(True)
        self.addSubview_(self.scroll)
        self.page = page = SheetBackground.alloc().initWithFrame_(((0, 0), (self.width - 40, 1)))
        self.scroll.setDocumentView_(page)
        self.tap = f"Tap {owner.mac_name}."
        self.bluetooth = illustration(page, "bluetooth", A.NSZeroRect, BLUETOOTH_ART, mac=owner.mac_name)
        self.zoom = illustration(page, "zoom", A.NSZeroRect, ZOOM_ART)
        self.start = session_button(self, "Start Pairing", owner, "startPairing:", primary=True)
        self.next_step = sheet_text(self, "", 20, 0, self.width - 40, 13, color=BODY)
        self.state = self.compact = None

    @objc.python_method
    def steps(self, compact):
        self.compact = compact
        for item in list(self.page.subviews()):
            if isinstance(item, A.NSTextField):
                item.removeFromSuperview()
        width = self.page.bounds().size.width
        size, heading, gap, image_width = (13, 15, 4, 252) if compact else (14, 17, 10, width)
        y = 0

        def line(copy, title=False, bold=()):
            nonlocal y
            field = sheet_text(self.page, copy, 0, y, width, heading if title else size,
                               A.NSFontWeightSemibold if title else A.NSFontWeightRegular,
                               INK if title else BODY, bold=bold)
            y = A.NSMaxY(field.frame()) + gap

        def picture(item, height):
            nonlocal y
            item.setFrame_(((round((width - image_width) / 2), y), (image_width, round(height * image_width / 340))))
            y = A.NSMaxY(item.frame()) + gap

        line("1. Pair from your iPhone", True)
        line("Settings → Accessibility → Touch →\n" + PAIRING_TIP, bold=(PAIRING_TIP,))
        picture(self.bluetooth, 93)
        line(self.tap + "\nConfirm only if both devices show the same code.", bold=(self.tap,))
        y += gap
        line("2. Turn on Zoom for taps and swipes", True)
        line(ZOOM_PATH + "\nLeave Zoom on at 1×.", bold=("Leave Zoom on at 1×.",))
        picture(self.zoom, 104)
        if not compact:
            line("Double-tap with three fingers to return to 1×.")
        self.page.setFrameSize_((width, y))

    @objc.python_method
    def arrange(self, device, live, stacked, can_enable):
        w, h = self.bounds().size
        x = round((w - self.page.bounds().size.width) / 2)
        ready = bool(device and device.ready())
        state = (bool(device), ready, live, stacked, can_enable)
        if self.state != state:
            self.state = state
            self.start.setHidden_(bool(device))
            self.next_step.setHidden_(not device or stacked)
            if can_enable:
                text = "Check that this iPhone is mirroring to this tab, then click Enable Control below the preview."
            elif ready:
                text = ("Keep the iPhone upright and check the input status below the preview." if live else
                        "Select this receiver in Screen Mirroring on the iPhone you just paired.")
            else:
                text = "Waiting for your iPhone… If you don’t see the Mac prompt, check behind this window."
            set_sheet_text(self.next_step, text, ("Enable Control", "Waiting for your iPhone…"))
        compact = h < 608
        if self.compact != compact:
            self.steps(compact)
        self.rule.setFrame_(((0, h - 2), (w, 2)) if stacked else ((0, 0), (2, h)))
        top = 44 if compact else 70
        self.header.setFrameOrigin_((x, 7 if compact else 20))
        self.code.setHidden_(stacked)
        self.code.setFrameOrigin_((w - 120, 11 if compact else 24))
        self.close.setFrame_(((w - 46, 5 if compact else 18), (30, 30)))
        if stacked:
            self.start.setFrame_(((w - 172, 4), (122, 34)))
        else:
            self.start.setFrame_(((x, top), (w - 2 * x, 36 if compact else 40)))
            self.next_step.setFrameOrigin_((x, top))
            top += 48 if compact else 62
        self.scroll.setFrame_(((x, top), (w - x, h - top - 4)))


class SettingsTab(A.NSButton):
    selected = False

    def drawRect_(self, rect):
        objc.super(SettingsTab, self).drawRect_(rect)
        width, height = self.bounds().size
        thickness = 2 if self.selected else 1
        (INK if self.selected else LINE).setFill()
        A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            ((0, height - thickness), (width, thickness)), thickness / 2, thickness / 2).fill()


class SettingsSheet(A.NSPanel):
    @objc.python_method
    def choices(self, title, items, icons, current, y, action, help_text):
        view = self.preferences
        width = view.bounds().size.width
        sheet_text(view, title, 0, y, width, 17, A.NSFontWeightSemibold, INK)
        buttons = []
        gap = 8
        step = (width + gap) / len(items)
        for i, (name, symbol) in enumerate(zip(items, icons)):
            item = session_button(view, name, self, action)
            item.setFont_(A.NSFont.systemFontOfSize_weight_(14, A.NSFontWeightMedium))
            if symbol:
                item.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
                item.setImagePosition_(A.NSImageLeft)
                item.setImageHugsTitle_(True)
            left = round(i * step)
            right = round((i + 1) * step) - gap
            item.setFrame_(((left, y + 35), (right - left, 38)))
            item.setTag_(i)
            buttons.append(item)
        self.select(buttons, current)
        return buttons, sheet_text(view, help_text, 0, y + 85, width, color=MUTED)

    @objc.python_method
    def select(self, buttons, index):
        for button in buttons:
            button.primary = button.tag() == index
            button.setAccessibilityLabel_(button.title() + (", selected" if button.primary else ""))
            button.restyle(False)

    @objc.python_method
    def build(self, receiver, board=None):
        from cloud_ui import CloudAccount
        self.setTitle_("Settings")
        self.setReleasedWhenClosed_(False)
        self.setBackgroundColor_(PAPER)
        self.setContentView_(SheetBackground.alloc().initWithFrame_(self.contentView().bounds()))
        view = self.contentView()
        width, height = view.bounds().size
        margin = 24
        inner = width - 2 * margin
        mark = illustration(view, "phone", ((margin - 5, 18), (46, 46)), "Phone Harness")
        center = A.NSMidY(mark.frame())
        heading = F.NSMutableAttributedString.alloc().initWithString_attributes_(
            "Settings\n", {A.NSFontAttributeName: A.NSFont.systemFontOfSize_weight_(22, A.NSFontWeightSemibold),
                           A.NSForegroundColorAttributeName: INK})
        heading.appendAttributedString_(F.NSAttributedString.alloc().initWithString_attributes_(
            f"{APP_NAME} by Phone Harness", {A.NSFontAttributeName: A.NSFont.systemFontOfSize_(12),
                                             A.NSForegroundColorAttributeName: MUTED}))
        title = A.NSTextField.labelWithAttributedString_(heading)
        title.sizeToFit()
        # Account for the extra leading above the larger first line.
        title.setFrameOrigin_((72, round(center - title.frame().size.height / 2 - 1.5)))
        view.addSubview_(title)
        self.done = done = session_button(view, "Done", self, "closeSettings:")
        done.setFont_(A.NSFont.systemFontOfSize_weight_(13, A.NSFontWeightMedium))
        done.setFrame_(((width - margin - 66, center - 16), (66, 32)))
        done.setKeyEquivalent_("\r")

        self.tabs = []
        left = margin
        for index, (title, span) in enumerate((("Preferences", 104), ("Account", 84),
                                               ("Cloud", 72), ("Setup", inner - 260))):
            tab = SettingsTab.buttonWithTitle_target_action_(title, self, "changeTab:")
            tab.setTag_(index)
            tab.setBordered_(False)
            tab.setAccessibilityRole_(A.NSAccessibilityRadioButtonRole)
            tab.setAccessibilitySubrole_(A.NSAccessibilityTabButtonSubrole)
            tab.setFrame_(((left, 76), (span, 42)))
            left += span
            view.addSubview_(tab)
            self.tabs.append(tab)

        top = A.NSMaxY(self.tabs[0].frame())
        self.preferences = SheetBackground.alloc().initWithFrame_(((margin, top), (inner, height - top)))
        view.addSubview_(self.preferences)
        self.themes, _ = self.choices(
            "Appearance", APPEARANCES, ("circle.lefthalf.filled", "sun.max", "moon"),
            appearance_index(), 26, "changeAppearance:", "System follows your Mac’s appearance.")
        divider = A.NSBox.alloc().initWithFrame_(((0, 157), (inner, 2)))
        divider.setBoxType_(A.NSBoxSeparator)
        self.preferences.addSubview_(divider)
        self.outputs, self.note = self.choices(
            "Audio", ("Mute", "iPhone · Coming soon"), ("speaker.slash", None),
            0, 184, None, "All mirroring sessions are muted.")
        self.outputs[1].setEnabled_(False)

        self.account_tab, self.cloud_tab, self.setup_tab = self.tabs[1:]
        self.account = CloudAccount.alloc().initWithFrame_(self.preferences.frame())
        self.account.build(board)
        view.addSubview_(self.account)
        self.cloud = SheetBackground.alloc().initWithFrame_(self.preferences.frame())
        view.addSubview_(self.cloud)
        self.build_cloud(inner)

        # Leave space outside the text column for an always-visible scroll bar.
        self.guide = A.NSScrollView.alloc().initWithFrame_(((margin, top), (width - margin, height - top)))
        self.page = SetupPage.alloc().initWithFrame_(((0, 0), (inner, 1)))
        self.page.build(receiver)
        self.guide.setDrawsBackground_(False)
        self.guide.setHasVerticalScroller_(True)
        self.guide.setAutohidesScrollers_(True)
        self.guide.setDocumentView_(self.page)
        view.addSubview_(self.guide)
        self.changeTab_(self.tabs[0])

    @objc.python_method
    def build_cloud(self, width):
        self.minutes_changed = False
        view = self.cloud
        sheet_text(view, "Default session length", 0, 26, width, 17, A.NSFontWeightSemibold, INK)
        try:
            self.cli_minutes = cloud_client.cli_minutes()
            minutes = cloud_client.duration()
        except cloud_client.Problem as error:
            sheet_text(view, str(error), 0, 61, width)
            return
        sheet_text(view, "Cloud checks the length when you start.", 0, 57, width, color=MUTED)
        field = self.minutes = A.NSTextField.alloc().initWithFrame_(((0, 98), (122, 34)))
        field.setControlSize_(A.NSControlSizeLarge)
        field.setBezelStyle_(A.NSTextFieldRoundedBezel)
        field.setFont_(A.NSFont.monospacedDigitSystemFontOfSize_weight_(18, A.NSFontWeightMedium))
        field.setAlignment_(A.NSTextAlignmentCenter)
        field.setAccessibilityLabel_("Default cloud session length in minutes")
        field.setStringValue_(str(minutes))
        field.setDelegate_(self)
        view.addSubview_(field)
        sheet_text(view, "minutes", 132, 105, 90, 15, color=INK)
        self.steps = []
        for delta, x, symbol in ((-1, width - 90, "minus"), (1, width - 41, "plus")):
            button = session_button(view, "", self, "changeMinutes:")
            button.setTag_(delta)
            button.setFrame_(((x, 98), (41, 34)))
            button.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
            button.setImagePosition_(A.NSImageOnly)
            button.setAccessibilityLabel_("Add one minute" if delta == 1 else "Subtract one minute")
            self.steps.append(button)
        self.limit = sheet_text(view, "", 0, 145, width, 13, color=MUTED)
        self.follow = session_button(view, f"Use CLI default ({self.cli_minutes} min)", self, "useDefault:")
        self.follow.setFrame_(((0, 184), (width, 36)))
        divider = A.NSBox.alloc().initWithFrame_(((0, 245), (width, 2)))
        divider.setBoxType_(A.NSBoxSeparator)
        view.addSubview_(divider)
        sheet_text(view, "Closing a tab leaves the phone running. Use the power button to end the session early.",
                   0, 266, width, 13, color=MUTED)
        self.follow_cli = not F.NSUserDefaults.standardUserDefaults().stringForKey_(cloud_client.MINUTES_KEY)
        self.update_minutes()

    @objc.python_method
    def update_minutes(self):
        value = cloud_client.parse_minutes(self.minutes.stringValue())
        valid = value is not None
        self.steps[0].setEnabled_(valid and value > 1)
        self.steps[1].setEnabled_(valid)
        self.follow.setEnabled_(not self.follow_cli)
        current = "Using CLI default" if self.follow_cli else "BetterMirroring only"
        help_text = f"{current} · New sessions only" if valid else "Enter a whole number of minutes, at least 1."
        self.limit.setTextColor_(MUTED if valid else DANGER)
        set_sheet_text(self.limit, help_text)
        return value

    def controlTextDidChange_(self, note):
        if note.object() == self.minutes:
            self.minutes_changed = True
            self.follow_cli = False
            self.update_minutes()

    def changeMinutes_(self, sender):
        value = self.update_minutes()
        if value is not None:
            self.minutes.setStringValue_(str(value + sender.tag()))
            self.minutes_changed = True
            self.follow_cli = False
            self.update_minutes()

    def useDefault_(self, sender):
        self.minutes.setStringValue_(str(self.cli_minutes))
        self.minutes_changed = True
        self.follow_cli = True
        self.update_minutes()

    def changeTab_(self, sender):
        self.preferences.setHidden_(sender.tag() != 0)
        self.account.setHidden_(sender != self.account_tab)
        if sender == self.account_tab:
            self.account.refresh()
        else:
            self.account.cancel_pending()
        self.cloud.setHidden_(sender != self.cloud_tab)
        self.guide.setHidden_(sender != self.setup_tab)
        for tab in self.tabs:
            tab.selected = tab == sender
            tab.setAccessibilityValue_(int(tab.selected))
            tab.setContentTintColor_(INK if tab.selected else MUTED)
            weight = A.NSFontWeightSemibold if tab.selected else A.NSFontWeightMedium
            tab.setFont_(A.NSFont.systemFontOfSize_weight_(14, weight))
            tab.setNeedsDisplay_(True)

    def changeAppearance_(self, sender):
        index = sender.tag()
        F.NSUserDefaults.standardUserDefaults().setObject_forKey_(APPEARANCES[index], "BetterMirroringAppearance")
        self.select(self.themes, index)
        apply_appearance(index)

    def closeSettings_(self, sender):
        if self.account.signing_out:
            return
        if self.minutes_changed:
            minutes = self.update_minutes()
            if minutes is None:
                self.changeTab_(self.cloud_tab)
                self.minutes.selectText_(None)
                return
            defaults = F.NSUserDefaults.standardUserDefaults()
            if self.follow_cli:
                defaults.removeObjectForKey_(cloud_client.MINUTES_KEY)
            else:
                defaults.setObject_forKey_(str(minutes), cloud_client.MINUTES_KEY)
        self.cancelOperation_(sender)

    def cancelOperation_(self, sender):
        if not self.account.signing_out:
            self.account.cancel_pending()
            self.sheetParent().endSheet_(self)
