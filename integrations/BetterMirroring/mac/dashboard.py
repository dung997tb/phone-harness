"""One window, independent receiver tabs, and a grid of their live canvases."""
import math
import weakref

import AppKit as A
import Foundation as F
import objc

from preview_ui import (CLOUD, EXPAND, INK, LINE, MUTED, PAPER, POSITIVE, SOFT, SURFACE, ReceiverCard,
                        SettingsSheet, button, button_shape, icon, label, session_button)
from reload_state import parse_layout
from devices import Devices, PhoneBook
from cloud_ui import BUTTON_STYLE, CloudPane, PhoneChooser


class BoardSurface(A.NSView):
    def drawRect_(self, rect):
        PAPER.setFill()
        A.NSRectFill(self.bounds())
        LINE.setFill()
        w, h = self.bounds().size
        A.NSRectFill(((0, h - 42), (w, 1)))
        SOFT.setFill()
        A.NSRectFill(((0, h - 41), (w, 41)))


class ReceiverTab(A.NSView):
    """Draw a raised tab with curved shoulders that meet the content surface."""
    selected = hover = False
    tracking = None
    cloud = False

    def updateTrackingAreas(self):
        objc.super(ReceiverTab, self).updateTrackingAreas()
        if self.tracking:
            self.removeTrackingArea_(self.tracking)
        self.tracking = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            A.NSZeroRect, A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveInKeyWindow |
            A.NSTrackingInVisibleRect, self, None)
        self.addTrackingArea_(self.tracking)

    def mouseEntered_(self, event):
        self.hover = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self.hover = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        w, h = self.bounds().size
        if self.selected:
            path = A.NSBezierPath.bezierPath()
            path.moveToPoint_((0, 0))
            path.curveToPoint_controlPoint1_controlPoint2_((9, 10), (6, 0), (9, 4))
            path.lineToPoint_((9, h - 11))
            path.curveToPoint_controlPoint1_controlPoint2_((20, h), (9, h - 4), (13, h))
            path.lineToPoint_((w - 20, h))
            path.curveToPoint_controlPoint1_controlPoint2_((w - 9, h - 11), (w - 13, h), (w - 9, h - 4))
            path.lineToPoint_((w - 9, 10))
            path.curveToPoint_controlPoint1_controlPoint2_((w, 0), (w - 9, 4), (w - 6, 0))
            PAPER.setFill()
            path.fill()
            LINE.setStroke()
            path.stroke()
        elif self.hover:
            PAPER.setFill()
            A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                A.NSInsetRect(self.bounds(), 6, 3), 8, 8).fill()
        else:
            LINE.setFill()
            A.NSRectFill(((w - 5, 9), (1, h - 18)))
        if self.cloud:
            CLOUD.setFill()
            A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                ((19, 1), (w - 38, 2)), 1, 1).fill()


class GridDocument(A.NSView):
    def isFlipped(self):
        return True


class TileCard(ReceiverCard):
    focused = hover = False
    control_color = None
    tracking = None

    def updateTrackingAreas(self):
        objc.super(TileCard, self).updateTrackingAreas()
        if self.tracking is None:
            self.tracking = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                A.NSZeroRect, A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveInKeyWindow |
                A.NSTrackingInVisibleRect, self, None)
            self.addTrackingArea_(self.tracking)

    @objc.python_method
    def set_hover(self, hover):
        if self.hover == hover:
            return
        self.hover = hover
        tile = self.tile()
        if tile:
            tile.layout_actions()

    def mouseEntered_(self, event):
        self.set_hover(True)

    def mouseExited_(self, event):
        self.set_hover(False)

    def viewDidHide(self):
        objc.super(TileCard, self).viewDidHide()
        self.set_hover(False)

    def drawRect_(self, rect):
        objc.super(TileCard, self).drawRect_(rect)
        if self.focused or self.control_color:
            (self.control_color or POSITIVE).setStroke()
            outline = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                A.NSInsetRect(self.bounds(), 1, 1), 16, 16)
            outline.setLineWidth_(2)
            outline.stroke()


class CardHomeButton(A.NSButton):
    """Reveal the shortcut over the title without moving the click target."""
    tracking = None
    hover = False

    def updateTrackingAreas(self):
        objc.super(CardHomeButton, self).updateTrackingAreas()
        if self.tracking:
            self.removeTrackingArea_(self.tracking)
        self.tracking = A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            A.NSZeroRect, A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveInKeyWindow |
            A.NSTrackingInVisibleRect, self, None)
        self.addTrackingArea_(self.tracking)

    def resetCursorRects(self):
        if self.isEnabled():
            self.addCursorRect_cursor_(self.visibleRect(), A.NSCursor.pointingHandCursor())

    def setEnabled_(self, enabled):
        if self.isEnabled() == enabled:
            return
        objc.super(CardHomeButton, self).setEnabled_(enabled)
        if self.window():
            self.window().invalidateCursorRectsForView_(self)
        self.setNeedsDisplay_(True)

    def mouseEntered_(self, event):
        self.hover = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self.hover = False
        self.setNeedsDisplay_(True)

    def viewDidHide(self):
        objc.super(CardHomeButton, self).viewDidHide()
        self.hover = False

    def drawRect_(self, rect):
        if not self.isEnabled() or not (self.hover or self.isHighlighted()
                                       or self.window().firstResponder() == self):
            return
        if self.superview().hover:
            # The footer already says Home. Keep the phone identifier legible.
            self.contentTintColor().setStroke()
            button_shape(self.bounds()).stroke()
            return
        # Cover long titles right up to the rounded corners.
        SURFACE.setFill()
        A.NSRectFill(self.bounds())
        shape = button_shape(self.bounds())
        (LINE if self.isHighlighted() else SOFT).setFill()
        shape.fill()
        LINE.setStroke()
        shape.stroke()
        objc.super(CardHomeButton, self).drawRect_(rect)

    def drawFocusRingMask(self):
        button_shape(self.bounds()).fill()


def scroll_area(parent, document):
    scroll = A.NSScrollView.new()
    scroll.setAutomaticallyAdjustsContentInsets_(False)
    scroll.setDrawsBackground_(False)
    scroll.setAutohidesScrollers_(True)
    scroll.setDocumentView_(document)
    parent.addSubview_(scroll)
    return scroll


class Tile:
    def __init__(self, board, pane):
        self.header = ReceiverTab.new()
        board.tabs.addSubview_(self.header)
        self.tab = button(self.header, "", board, "select:")
        self.tab.setBordered_(False)
        self.tab.setAccessibilityRole_(A.NSAccessibilityRadioButtonRole)
        self.tab.setImagePosition_(A.NSImageLeft)
        self.tab.setImageHugsTitle_(True)
        self.tab.cell().setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.close = icon(self.header, board, "closeTab:", "xmark", "Close tab")
        self.close.setSymbolConfiguration_(
            A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(10, A.NSFontWeightMedium))
        self.card = TileCard.new()
        self.card.tile = weakref.ref(self)
        board.tiles.addSubview_(self.card)
        self.expand = icon(self.card, board, "expand:", "arrow.up.left.and.arrow.down.right.circle.fill", "Expand")
        self.expand.setContentTintColor_(EXPAND)
        self.expand.setSymbolConfiguration_(
            A.NSImageSymbolConfiguration.configurationWithPointSize_weight_(17, A.NSFontWeightMedium))
        self.tools = session_button(self.card, "Menu", board, "controls:")
        self.tools.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("slider.horizontal.3", None))
        self.tools.setImageHugsTitle_(True)
        self.tools.setFont_(A.NSFont.systemFontOfSize_weight_(12, A.NSFontWeightMedium))
        self.tools.setAccessibilityRole_(A.NSAccessibilityCheckBoxRole)
        self.heading = label(self.card, 13, A.NSFontWeightSemibold)
        self.heading.setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
        self.home = self.footer_home = self.home_target = None
        self.header.cloud = isinstance(pane, CloudPane)
        if self.header.cloud:
            self.kind = label(self.card, 11, A.NSFontWeightMedium, MUTED)
            self.kind.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            self.retry = session_button(self.card, "Reconnect", pane, "reconnect:", True)
        else:
            self.canvas = type(pane.canvas).new()
            self.canvas.owner = pane
            self.canvas.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
            self.card.addSubview_(self.canvas)
        self.empty = label(self.card, 13, color=MUTED)
        self.status = label(self.card, 12, A.NSFontWeightMedium)
        self.status.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

    def layout_header(self, index, width):
        self.header.setFrame_(((index * width, 0), (width, 35)))
        self.tab.setFrame_(((9, 2), (width - 43, 30)))
        self.close.setFrame_(((width - 35, 5), (24, 24)))

    def layout(self, x, y, width, height):
        self.card.setFrame_(((x, y), (width, height)))
        self.expand.setFrame_(((6, height - 37), (26, 26)))
        if self.header.cloud:
            self.retry.setFrame_(((width / 2 - 58, height / 2 - 18), (116, 36)))
        else:
            self.canvas.setFrame_(((10, 36), (width - 20, height - 84)))
        self.empty.setFrame_(((8, height / 2 - 24), (width - 16, 40)))
        self.status.setFrame_(((8, 10), (width - 16, 18)))

    def layout_actions(self):
        # Only the header and footer react to hover. The video and its
        # input coordinates stay fixed, including during a drag.
        width, height = self.card.bounds().size
        hover = self.card.hover
        self.tools.plain = not hover
        self.tools.setImagePosition_(A.NSImageLeft if hover else A.NSImageOnly)
        self.tools.setFrame_(((33, height - 38), (68 if hover else 26, 28)))
        left = A.NSMaxX(self.tools.frame()) + (5 if hover else 2)
        room = width - left - 8
        self.heading.setStringValue_(self.title)
        stacked = self.header.cloud and self.heading.cell().cellSize().width > room
        if self.header.cloud:
            self.kind.setHidden_(not stacked)
            if stacked:
                self.kind.setFrame_(((left, height - 23), (room, 16)))
                self.heading.setStringValue_(self.code)
        self.heading.setFrame_(((left, height - (41 if stacked else 34)), (room, 21)))
        reveal = hover and self.footer_home is not None and self.idle_status
        self.status.setHidden_(reveal)
        if self.home:
            text_width = self.heading.cell().cellSize().width
            if stacked:
                text_width = max(text_width, self.kind.cell().cellSize().width)
            hit_width = min(room + 4, max(88, text_width + 12))
            self.home.setFrame_(((left + (room - hit_width) / 2, height - 42), (hit_width, 36)))
            self.home.setNeedsDisplay_(True)
            self.footer_home.setFrame_(((round((width - 92) / 2), 5), (92, 27)))
            self.footer_home.setHidden_(not reveal)

    def show_controls(self, active):
        self.card.control_color = (CLOUD if self.header.cloud else POSITIVE) if active else None
        self.card.setNeedsDisplay_(True)
        self.tools.tint = self.card.control_color
        self.tools.restyle(self.tools.hover)
        self.tools.setAccessibilityValue_(int(active))
        title = ("Hide controls for " if active else "Show controls for ") + self.title
        self.tools.setToolTip_(title)
        self.tools.setAccessibilityLabel_(title)

    def home_route(self, pane):
        if self.header.cloud:
            if (pane.viewer and not pane.changing and not pane.finished and not pane.disposed
                    and "nav.home" in pane.actions):
                return pane.buttons
        elif (pane.controls and pane.session and not pane.session.stopping
              and pane.session.screen is pane.controls.screen and pane.device is pane.controls.device
              and pane.controls.valid()):
            return pane.controls
        return None

    def update_home(self, pane):
        # Both shortcuts are bound to the same verified route. Replace both
        # buttons when that route changes so late clicks cannot cross sessions.
        target = self.home_route(pane)
        if target is not self.home_target:
            self.home_target = target
            if self.home:
                self.home.removeFromSuperview()
                self.footer_home.removeFromSuperview()
                self.home = self.footer_home = None
            if target:
                self.home = CardHomeButton.buttonWithTitle_target_action_(
                    f"Home\n{self.code}", pane.dashboard, "cardHome:")
                self.home.setBordered_(False)
                self.home.setFont_(A.NSFont.systemFontOfSize_weight_(12, A.NSFontWeightSemibold))
                self.home.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("house", None))
                self.home.setImagePosition_(A.NSImageLeft)
                self.home.setImageHugsTitle_(True)
                self.home.setContentTintColor_(CLOUD if self.header.cloud else POSITIVE)
                self.card.addSubview_(self.home)
                self.footer_home = session_button(self.card, "Home", pane.dashboard, "cardHome:")
                self.footer_home.setImage_(self.home.image())
                self.footer_home.setImagePosition_(A.NSImageLeft)
                self.footer_home.setImageHugsTitle_(True)
                self.footer_home.tint = self.home.contentTintColor()
                self.footer_home.restyle(False)
        hint = "Home unavailable for this session" if self.header.cloud else "Enable control to use Home"
        for field in ([self.heading, self.kind] if self.header.cloud else [self.heading]):
            field.setAccessibilityElement_(self.home is None)
            field.setToolTip_(None if self.home else f"{self.title} · {hint}")
        if self.home:
            for item in (self.home, self.footer_home):
                item.setAccessibilityLabel_(f"Home on {self.title}")
                item.setToolTip_(f"Go to the Home Screen on {self.title}")
                item.setEnabled_(not self.header.cloud or not pane.sending)

    def update(self, pane, selected):
        self.header.selected = selected
        self.header.setNeedsDisplay_(True)
        self.tab.setAccessibilityValue_(int(selected))
        self.tab.setAccessibilitySelected_(selected)
        self.tab.setFont_(A.NSFont.systemFontOfSize_weight_(12, A.NSFontWeightSemibold if selected else A.NSFontWeightRegular))
        if self.header.cloud:
            phone = pane.link.phone
            self.code = phone.display_code(pane.link.sid)
            self.title = phone.display_name(pane.link.sid)
            self.kind.setStringValue_(phone.label)
        else:
            self.code = self.title = pane.session.name.split()[-1] if pane.session else "Setup"
        self.idle_status = not self.header.cloud or pane.idle_status
        self.update_home(pane)
        self.layout_actions()
        self.expand.setToolTip_(f"Expand {self.title}")
        self.expand.setAccessibilityLabel_(self.expand.toolTip())
        self.show_controls(pane.dashboard.tools.pane is pane)
        pane.dashboard.tools.refresh(pane)
        if self.header.cloud:
            name = f"Cloud · {self.title} · {phone.detail}"
            self.tab.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_("cloud.fill", None))
            self.tab.setTitle_(self.title)
            if self.tab.fittingSize().width > self.tab.bounds().size.width:
                self.tab.setTitle_(self.code)
            self.tab.setAccessibilityLabel_(name)
            self.tab.setToolTip_(name)
            self.tab.setContentTintColor_(CLOUD)
            self.close.setToolTip_("Close tab" if pane.finished else "Disconnect viewer · Session keeps running")
            self.close.setAccessibilityLabel_(f"Close {name}" if pane.finished else
                                              f"Disconnect {name} without ending the session")
            self.heading.setTextColor_(CLOUD)
            self.retry.setHidden_(pane.retry.isHidden())
            self.retry.setAccessibilityLabel_(f"Reconnect {name}")
            self.empty.setHidden_(pane.viewer is not None or not pane.retry.isHidden())
            self.empty.setStringValue_(pane.message.stringValue())
            self.status.setTextColor_(CLOUD)
            self.status.setStringValue_(pane.status.stringValue())
            self.status.setToolTip_(pane.status.stringValue())
            return
        session = pane.session
        code = self.code
        image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "iphone" if session else "plus.rectangle", None)
        self.tab.setImage_(image)
        self.tab.setTitle_(code)
        self.tab.setAccessibilityLabel_(f"Receiver {code}" if session else "Connection setup")
        self.tab.setToolTip_(None)
        if pane.phone.label:
            self.tab.setToolTip_(pane.phone.title(code))
            self.tab.setAccessibilityLabel_(pane.phone.title(code))
            if pane.controls:
                self.tab.setTitle_(f"{code} · {pane.phone.label}")
                if self.tab.fittingSize().width > self.tab.bounds().size.width:
                    self.tab.setImage_(None)
                    self.tab.setFont_(A.NSFont.systemFontOfSize_weight_(
                        11, A.NSFontWeightSemibold if selected else A.NSFontWeightRegular))
                if self.tab.fittingSize().width > self.tab.bounds().size.width:
                    self.tab.setTitle_(code)
                    self.tab.setImage_(image)
        self.tab.setContentTintColor_(INK if selected else MUTED)
        title = f"Close receiver {code}" if session else "Close setup tab"
        self.close.setAccessibilityLabel_(title)
        self.close.setToolTip_(title)
        self.empty.setHidden_(bool(pane.last))
        self.canvas.setHidden_(not pane.last)
        self.empty.setStringValue_(pane.status.stringValue() if session else "Expand to set up this phone.")
        text = pane.status.stringValue() if pane.controls else "View only" if pane.last else ""
        if pane.enable_button:
            text = "Expand to enable control"
        self.status.setStringValue_(text)
        self.status.setToolTip_(text)
        self.status.setTextColor_(POSITIVE if pane.controls else MUTED)
        self.canvas.setAccessibilityLabel_(f"Receiver {code}. {text}")


class GridControls(A.NSView):
    """A temporary replacement for the tab strip, bound to one visible card."""
    pane = binding = None

    @objc.python_method
    def build(self, board):
        self.dismiss = icon(self, board, "dismissControls:", "xmark", "Close controls and show tabs")
        self.dismiss.setKeyEquivalent_("\x1b")
        self.name = label(self, 13, A.NSFontWeightSemibold)
        self.name.setAlignment_(A.NSTextAlignmentLeft)
        self.name.setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
        self.items = {}
        self.setHidden_(True)
        board.root.addSubview_(self)

    @objc.python_method
    def snapshot(self, pane):
        # Rebuild when the stream, input route or the API's capabilities
        # change. A mouse-up on an old button must never use a new route.
        if isinstance(pane, CloudPane):
            return (pane.link, pane.link.sid, pane.viewer, pane.buttons, tuple(pane.actions),
                    pane.finished, pane.changing, pane.retry.isHidden())
        return (pane.session, pane.video_screen, pane.controls, pane.device,
                bool(pane.session and pane.session.stopping))

    @objc.python_method
    def active(self, pane):
        board = pane.dashboard
        return (self.pane is pane and board.in_grid and board.selected(pane) and not self.isHidden()
                and self.binding == self.snapshot(pane))

    @objc.python_method
    def bind(self, pane):
        if self.pane:
            self.pane.tile.show_controls(False)
        self.pane, self.binding = pane, None
        self.setHidden_(pane is None)
        if pane:
            pane.tile.show_controls(True)
            self.refresh(pane)
        else:
            self.clear_items()

    @objc.python_method
    def clear_items(self):
        for item in self.items.values():
            item.removeFromSuperview()
        self.items.clear()

    @objc.python_method
    def add_item(self, key, title, symbol, width):
        item = session_button(self, title, self, "invoke:")
        if symbol == "power":
            item.destructive = True
            item.restyle(False)
        item.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
        item.setToolTip_(f"{title} · {self.pane.tile.title}")
        item.setAccessibilityLabel_(item.toolTip())
        item.full_width = width
        self.items[key] = item

    @objc.python_method
    def refresh(self, pane):
        if self.pane is not pane:
            return
        binding = self.snapshot(pane)
        cloud = isinstance(pane, CloudPane)
        if self.binding != binding:
            self.binding = binding
            self.clear_items()
            self.name.setTextColor_(CLOUD if cloud else INK)
            self.name.setToolTip_(pane.tile.title)
            self.name.setAccessibilityLabel_(pane.tile.title)
            if cloud:
                for op in pane.actions:
                    self.add_item(op, *BUTTON_STYLE[op])
                if not pane.changing and (pane.viewer or not pane.retry.isHidden()):
                    self.add_item("reconnect", "Reconnect", "arrow.clockwise", 96)
                if pane.link.sid and not pane.finished and not pane.changing:
                    self.add_item("end", "End Cloud Session", "power", 28)
            elif not pane.session or not pane.session.stopping:
                if pane.controls:
                    self.add_item("home", *BUTTON_STYLE["nav.home"])
                    self.add_item("disconnect", "Stop Control", "hand.raised.slash", 102)
                else:
                    self.add_item("setup", "Open Setup", "arrow.up.left.and.arrow.down.right", 100)
                if pane.session:
                    self.add_item("details", "Connection Details", "info.circle", 28)
                    self.add_item("stop", "Stop Session", "power", 28)
            self.resize()
        if cloud:
            for op in pane.actions:
                self.items[op].setEnabled_(not pane.sending)
        elif "home" in self.items:
            self.items["home"].setEnabled_(pane.tile.home_route(pane) is not None)

    @objc.python_method
    def resize(self):
        if not self.pane:
            return
        w = self.bounds().size.width
        self.dismiss.setFrame_(((5, 7), (28, 28)))
        tile = self.pane.tile
        sizes = [item.full_width for item in self.items.values()]
        # Reserve room for the identifier even with every API button present.
        gap = 3 if w < 510 else 6
        room = w - 116
        for i in reversed(range(len(sizes))):
            if sum(sizes) + gap * (len(sizes) - 1) <= room:
                break
            sizes[i] = 28
        x = w - 8 - sum(sizes) - gap * (len(sizes) - 1)
        self.name.setFrame_(((38, 11), (x - 44, 19)))
        self.name.setStringValue_(tile.title)
        if self.name.cell().cellSize().width > x - 44:
            self.name.setStringValue_(tile.code)
        for item, width in zip(self.items.values(), sizes):
            item.setImagePosition_(A.NSImageOnly if width == 28 else A.NSNoImage)
            item.setFrame_(((x, 6), (width, 30)))
            x += width + gap

    def invoke_(self, sender):
        pane = self.pane
        op = next((key for key, item in self.items.items() if item == sender), None)
        if (not op or not sender.isEnabled() or not pane or not self.active(pane)
                or self.window().attachedSheet()):
            return
        if isinstance(pane, CloudPane):
            if op == "reconnect":
                pane.reconnect_(sender)
            elif op == "end":
                pane.endSession_(sender)
            else:
                pane.run_action(op, sender)
        elif op == "home" and pane.tile.home_route(pane) is pane.controls:
            pane.home_(sender)
        elif op == "disconnect":
            pane.act_(sender)
        elif op == "setup":
            pane.dashboard.expand_(pane.tile.expand)
        elif op == "details":
            pane.details_(sender)
        elif op == "stop":
            pane.stopSession_(sender)


class Dashboard(F.NSObject):
    @objc.python_method
    def build(self, first):
        self.window = first.window
        self.first = first
        self.root = BoardSurface.alloc().initWithFrame_(first.view.bounds())
        self.window.setContentView_(self.root)
        self.tabs = A.NSView.new()
        self.strip = scroll_area(self.root, self.tabs)
        self.tiles = GridDocument.new()
        self.grid = scroll_area(self.root, self.tiles)
        self.grid.setHasVerticalScroller_(True)
        self.settings_button = icon(self.root, self, "settings:", "gearshape", "Settings")
        self.directory = icon(self.root, self, "devices:", "list.bullet", "Local devices")
        self.toggle = icon(self.root, self, "toggle:", "square.grid.2x2", "Grid view")
        self.toggle.setButtonType_(A.NSButtonTypeToggle)
        self.toggle.setAlternateImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "square.grid.2x2.fill", None))
        self.toggle.setAccessibilityRole_(A.NSAccessibilityCheckBoxRole)
        self.plus = icon(self.root, self, "add:", "plus", "Add a phone")
        self.toolbar_buttons = (self.settings_button, self.directory, self.toggle, self.plus)
        self.tools = GridControls.new()
        self.tools.build(self)
        self.book = PhoneBook()
        self.listing = Devices.new()
        self.listing.build(self)
        self.chooser = PhoneChooser.new()
        self.chooser.build(self)
        self.panes = []
        self.in_grid = False
        self.current = first
        self.attach(first)

    def devices_(self, sender):
        if self.window.attachedSheet():
            return
        self.release_contacts()
        self.window.makeFirstResponder_(None)
        self.reset_picker()
        self.listing.setHidden_(False)
        self.layout()

    @objc.python_method
    def attach(self, pane, *, select=True):
        pane.dashboard = self
        if not isinstance(pane, CloudPane):
            pane.welcome.picker.saved_choices = pane.saved_choices
            pane.welcome.picker.assigned_to = pane.assigned_to
        pane.view.setClipsToBounds_(True)
        self.root.addSubview_(pane.view)
        pane.tile = Tile(self, pane)
        self.panes.append(pane)
        if select:
            self.show(pane)

    @objc.python_method
    def engage(self, pane):
        # Change the tab highlight only. Moving a tile, reparenting a viewer
        # or resetting focus here could swallow the first tap or interrupt a drag.
        if (not self.in_grid or self.current is pane or pane not in self.panes
                or self.grid.isHidden() or self.window.attachedSheet()):
            return
        self.dismissControls_(None)
        previous, self.current = self.current, pane
        previous.tile.update(previous, False)
        pane.tile.update(pane, True)
        pane.tile.header.scrollRectToVisible_(pane.tile.header.bounds())

    @objc.python_method
    def selected(self, pane):
        return self.current is pane and self.listing.isHidden() and self.chooser.isHidden()

    @objc.python_method
    def showing(self, pane):
        return self.selected(pane) and not self.in_grid

    @objc.python_method
    def multiple(self):
        return sum(p.session is not None for p in self.panes) > 1

    @objc.python_method
    def release_contacts(self):
        for pane in self.panes:
            if pane.controls:
                pane.controls.release()

    @objc.python_method
    def reset_picker(self):
        if not isinstance(self.current, CloudPane):
            picker = self.current.welcome.picker
            if picker.timer:
                picker.reset()
            self.current.last_state = None

    @objc.python_method
    def show(self, pane):
        """Select a phone without changing the user's grid toggle."""
        self.dismissControls_(None)
        self.listing.setHidden_(True)
        self.chooser.dismiss()
        self.release_contacts()
        self.window.makeFirstResponder_(None)
        self.reset_picker()
        self.current = pane
        self.layout()
        pane.tile.header.scrollRectToVisible_(pane.tile.header.bounds())
        if self.in_grid:
            pane.tile.card.scrollRectToVisible_(pane.tile.card.bounds())
        elif isinstance(pane, CloudPane):
            if pane.viewer:
                self.window.makeFirstResponder_(pane.viewer)
        elif pane.controls:
            self.window.makeFirstResponder_(pane.canvas)

    def add_(self, sender):
        if self.window.attachedSheet() or not self.chooser.isHidden():
            return
        self.release_contacts()
        self.window.makeFirstResponder_(None)
        self.reset_picker()
        self.chooser.setHidden_(False)
        self.chooser.refresh_(None)
        self.layout()
        self.chooser.document.scrollPoint_((0, 0))
        self.window.makeFirstResponder_(self.chooser.search)

    def addLocal_(self, sender):
        self.show(self.blank_tab())

    @objc.python_method
    def cloud_tab(self, phone, *, reuse_ended=True):
        tabs = [p for p in self.panes if isinstance(p, CloudPane) and p.link.phone.key == phone.key]
        if phone.temporary:
            # Temporary phones have no persistent identity. Never replace a
            # different live session or mistake it for the one being reopened.
            for p in tabs:
                if p.link.sid == phone.sid:
                    return p
            if not reuse_ended:
                return None
            return next((p for p in tabs if p.finished and not p.changing), None)
        return next(iter(tabs), None)

    @objc.python_method
    def open_cloud(self, phone, minutes):
        self.open_cloud_tabs([phone], minutes)

    @objc.python_method
    def open_cloud_tabs(self, phones, minutes=None):
        if not phones or (len(phones) > 1 and any(not phone.sid for phone in phones)):
            return  # Only a single, confirmed start may create a session.
        # Lay out the tabs and move focus once. For a batch, reserve ended
        # temporary tabs for exact session matches later in the list.
        first = None
        pending = []
        for phone in phones:
            pane = self.cloud_tab(phone, reuse_ended=len(phones) == 1)
            if pane is None:
                pane = CloudPane.new()
                pane.build(self, phone)
                self.attach(pane, select=False)
                pending.append((pane, phone))
            elif not pane.changing and not pane.already_open(phone):
                pending.append((pane, phone))
            if first is None:
                first = pane
        self.show(first)
        for pane, phone in pending:
            pane.begin(phone, minutes)

    @objc.python_method
    def blank_tab(self):
        for pane in self.panes:
            if not isinstance(pane, CloudPane) and pane.session is None and not pane.welcome.picker.selection:
                return pane
        return self.new_tab()

    @objc.python_method
    def new_tab(self):
        pane = type(self.first).new()
        pane.make_window(self.window)
        pane.welcome.show(ended=True)
        self.attach(pane)
        return pane

    @objc.python_method
    def restore(self, value):
        saved = parse_layout(value)
        if not saved:
            return
        selected, grid, slots = saved
        for i, previous in enumerate(slots):
            pane = self.panes[0] if i == 0 else self.new_tab()
            if previous != "-":
                # Reopen listeners only. The phone initiates a fresh AirPlay
                # connection and the user chooses where control goes again.
                pane.reloaded_from = previous
                pane.startSession_(None)
        self.in_grid = grid
        self.show(self.panes[selected])

    def select_(self, sender):
        for pane in self.panes:
            if sender == pane.tile.tab:
                self.show(pane)
                return

    def stepTab_(self, sender):
        if self.window.attachedSheet() or not self.selected(self.current) or len(self.panes) < 2:
            return
        index = (self.panes.index(self.current) + sender.tag()) % len(self.panes)
        self.show(self.panes[index])

    def numberedTab_(self, sender):
        if self.window.attachedSheet() or not self.selected(self.current):
            return
        number = sender.tag()
        if number == 9 or number <= len(self.panes):
            self.show(self.panes[-1 if number == 9 else number - 1])

    def closeActiveTab_(self, sender):
        # Close the visible surface first. Never stop a phone behind a sheet.
        sheet = self.window.attachedSheet()
        if sheet:
            if isinstance(sheet, SettingsSheet):
                sheet.cancelOperation_(sender)
        elif not self.chooser.isHidden():
            self.chooser.done_(sender)
        elif not self.listing.isHidden():
            self.listing.done_(sender)
        else:
            self.closeTab_(self.current.tile.close)

    def closeTab_(self, sender):
        pane = next((p for p in self.panes if sender == p.tile.close), None)
        if not pane or self.window.attachedSheet():
            return
        if isinstance(pane, CloudPane):
            if pane.changing and not pane.link.sid and not pane.finished:
                pane.notice("Waiting for start confirmation…")
                return
            self.remove(pane)
            return
        session = pane.session
        if pane.close_when_stopped:
            return
        if session and pane.last and not session.stopping:
            alert = A.NSAlert.new()
            alert.setMessageText_(f"Close {session.name}?")
            alert.setInformativeText_("This ends video and control for this receiver.")
            alert.addButtonWithTitle_("Close Tab")
            alert.addButtonWithTitle_("Cancel")

            def finish(result):
                if result == A.NSAlertFirstButtonReturn and pane.session is session:
                    self.remove(pane)

            alert.beginSheetModalForWindow_completionHandler_(self.window, finish)
        else:
            self.remove(pane)

    @objc.python_method
    def remove(self, pane):
        if pane not in self.panes:
            return
        if len(self.panes) == 1:
            self.window.performClose_(None)
            return
        if pane.session:
            pane.close_when_stopped = True
            pane.stopSession_(None)
            return
        if isinstance(pane, CloudPane):
            pane.shutdown()
        else:
            pane.welcome.picker.reset()
        index = self.panes.index(pane)
        self.panes.remove(pane)
        for view in (pane.view, pane.tile.header, pane.tile.card):
            view.removeFromSuperview()
        if self.current is pane:
            self.show(self.panes[min(index, len(self.panes) - 1)])
        else:
            self.layout()

    def toggle_(self, sender):
        self.in_grid = not self.in_grid
        self.show(self.current)

    def expand_(self, sender):
        if self.grid.isHidden() or self.window.attachedSheet():
            return
        for pane in self.panes:
            if pane.tile.expand == sender:
                self.in_grid = False
                self.show(pane)
                return

    def cardHome_(self, sender):
        if not sender or sender.isHiddenOrHasHiddenAncestor() or self.grid.isHidden() or self.window.attachedSheet():
            return
        pane = next((p for p in self.panes if sender in (p.tile.home, p.tile.footer_home)), None)
        if not pane or not sender.isEnabled() or pane.tile.home_target is not pane.tile.home_route(pane):
            return
        self.window.makeFirstResponder_(None)
        self.engage(pane)
        if isinstance(pane, CloudPane):
            pane.press(pane.tile.home_target, "nav.home", from_card=True)
        else:
            pane.home_(sender)

    def controls_(self, sender):
        if self.grid.isHidden() or self.window.attachedSheet():
            return
        for pane in self.panes:
            if pane.tile.tools == sender:
                self.release_contacts()
                self.window.makeFirstResponder_(None)
                self.engage(pane)
                self.tools.bind(None if self.tools.pane is pane else pane)
                self.sync_strip()
                return

    def dismissControls_(self, sender):
        if self.tools.pane:
            self.tools.bind(None)
            self.sync_strip()

    @objc.python_method
    def sync_strip(self):
        listing = not self.listing.isHidden() or not self.chooser.isHidden()
        if (listing or not self.in_grid) and self.tools.pane:
            self.tools.bind(None)
        for control in (self.strip, *self.toolbar_buttons):
            control.setHidden_(listing or self.tools.pane is not None)

    def settings_(self, sender):
        if self.window.attachedSheet():
            return
        owner = self.first if isinstance(self.current, CloudPane) else self.current
        owner.settings_(sender)
        if owner.setup and sender == self.chooser.account_link:
            owner.setup.changeTab_(owner.setup.account_tab)

    @objc.python_method
    def layout(self):
        w, h = self.root.bounds().size
        listing = not self.listing.isHidden() or not self.chooser.isHidden()
        n = len(self.panes)
        bar = 42
        body = ((0, 0), (w, h - bar))
        self.sync_strip()
        self.tools.setFrame_(((0, h - bar), (w, bar)))
        self.tools.resize()
        spacing = 34 if w < 440 else 38
        left = w - 40 - spacing * (len(self.toolbar_buttons) - 1)
        for i, item in enumerate(self.toolbar_buttons):
            item.setFrame_(((left + spacing * i, h - 37), (32, 32)))
        self.toggle.setContentTintColor_(POSITIVE if self.in_grid else INK)
        self.toggle.setState_(int(self.in_grid))
        self.toggle.setAccessibilityValue_(int(self.in_grid))
        self.toggle.setToolTip_("Turn off grid view" if self.in_grid else "Show all phones")
        room = left - 8
        resized = self.strip.frame().size.width != room
        self.strip.setFrame_(((3, h - bar), (room, bar)))
        minimum = 116 if any(p.tile.header.cloud for p in self.panes) else 110
        tab_width = max(minimum, min(160, int(room / n)))
        self.tabs.setFrameSize_((max(n * tab_width, room), bar))
        self.grid.setHidden_(not self.in_grid or listing)
        self.grid.setFrame_(body)
        width, height = self.grid.contentSize()
        cols = min(n, max(2, int(width // 190)))
        rows = math.ceil(n / cols)
        tw = math.floor((width - 12) / cols)
        th = max(248, math.floor((height - 12) / rows))
        self.tiles.setFrameSize_((width, max(height, rows * th + 12)))
        for index, pane in enumerate(self.panes):
            pane.view.setHidden_(listing or self.in_grid or self.current is not pane)
            pane.view.setFrame_(body)
            tile = pane.tile
            tile.layout_header(index, tab_width)
            tile.layout(12 + index % cols * tw, 12 + index // cols * th, tw - 12, th - 12)
            pane.layout()
            tile.update(pane, pane is self.current)
            if isinstance(pane, CloudPane):
                continue
            if self.in_grid:
                tile.canvas.setImage_(pane.canvas.image())
            else:
                tile.canvas.setImage_(None)
        if resized and not listing:
            header = self.current.tile.header
            header.scrollRectToVisible_(header.bounds())
        self.listing.refresh()
        if not self.chooser.isHidden():
            self.chooser.resize()
