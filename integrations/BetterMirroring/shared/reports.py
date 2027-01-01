"""Standard HID reports for the Windows Bluetooth peripheral."""

# One keyboard and one relative pointer. Each GATT Report Reference carries
# the report ID, so the notification body starts directly with the payload.
KEYBOARD, POINTER = 1, 2
INPUT, OUTPUT = 1, 2
MAP = bytes.fromhex("""
    05 01 09 06 a1 01 85 01
    05 07 19 e0 29 e7 15 00 25 01 75 01 95 08 81 02
    75 08 95 01 81 01
    05 08 19 01 29 05 75 01 95 05 91 02
    75 03 95 01 91 01
    05 07 19 00 29 65 15 00 25 65 75 08 95 06 81 00 c0
    05 01 09 02 a1 01 85 02 09 01 a1 00
    05 09 19 01 29 03 15 00 25 01 95 03 75 01 81 02
    95 01 75 05 81 01
    05 01 09 30 09 31 09 38 15 81 25 7f 75 08 95 03 81 06
    c0 c0
""")
IDLE = bytes(8)

# Consumer Control / Menu (0x0C, 0x40) is the iPhone Home button.
# One input bit, seven padding bits. The GATT reference supplies the ID.
HOME = 3
HOME_MAP = (bytes.fromhex("05 0c 09 01 a1 01 85") + bytes([HOME])
            + bytes.fromhex("09 40 15 00 25 01 75 01 95 01 81 02 75 07 81 03 c0"))


US_KEYS = {}
for start, lower, upper in (
    (4, "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    (30, "1234567890", "!@#$%^&*()"),
    (44, " -=[]\\", " _+{}|"),
    (51, ";'`,./", ':"~<>?'),
):
    for code, (plain, shifted) in enumerate(zip(lower, upper), start):
        US_KEYS[shifted] = (2, code)
        US_KEYS[plain] = (0, code)

SPECIAL = {"Enter": 40, "Escape": 41, "Backspace": 42, "Tab": 43,
           "Home": 74, "PageUp": 75, "Delete": 76, "End": 77, "PageDown": 78,
           "ArrowRight": 79, "ArrowLeft": 80, "ArrowDown": 81, "ArrowUp": 82}


def key_report(key, modifiers=0):
    if key in SPECIAL:
        code = SPECIAL[key]
    elif key in US_KEYS:
        shift, code = US_KEYS[key]
        modifiers |= shift
    else:
        raise ValueError("Use a US keyboard character or navigation key.")
    return bytes([modifiers, 0, code, 0, 0, 0, 0, 0])


def strokes(text):
    """US keyboard layout. Never interpret text as a shortcut or Return."""
    if not all(ch in US_KEYS for ch in text):
        raise ValueError("This phone needs US keyboard characters.")
    for ch in text:
        yield key_report(ch)
        yield IDLE


def pointer_packet(buttons, dx, dy, wheel):
    for value, lo, hi in ((buttons, 0, 7), (dx, -127, 127), (dy, -127, 127), (wheel, -10, 10)):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError("Invalid mouse input.")
    return bytes([buttons, dx & 255, dy & 255, wheel & 255])


def connected(device):
    clients = device.clients()
    peers = set().union(*clients.values())
    if len(peers) > 1:
        raise RuntimeError("More than one Bluetooth device connected.")
    if device.active_id and device.active_id not in clients[KEYBOARD]:
        raise RuntimeError("Bluetooth keyboard disconnected or changed.")
    if clients[KEYBOARD]:
        device.active_id = next(iter(clients[KEYBOARD]))
    return bool(device.active_id)


KEY_NAMES = {"return":"Enter", "enter":"Enter", "esc":"Escape", "escape":"Escape",
             "backspace":"Backspace", "delete":"Delete", "space":" ", "tab":"Tab",
             "left":"ArrowLeft","right":"ArrowRight","up":"ArrowUp","down":"ArrowDown",
             "pageup":"PageUp","pagedown":"PageDown","home":"Home","end":"End"}
MODIFIERS = {"ctrl":1, "control":1, "shift":2, "alt":4, "option":4, "cmd":8, "command":8}


def keys(combo):
    *mods, char = combo.lower().split("+")
    mask = 0
    for mod in mods:
        if mod not in MODIFIERS:
            raise ValueError("Unknown keyboard modifier.")
        mask |= MODIFIERS[mod]
    key = key_report(KEY_NAMES.get(char, char), mask)
    if mask:
        held = bytes([mask]) + bytes(7)
        return (held, key, held, IDLE)
    return (key, IDLE)
