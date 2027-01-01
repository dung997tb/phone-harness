"""One-shot development restart handoff. No credentials, Bluetooth identity or phone data."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import tempfile

RELOAD_NOTIFICATION = "com.phone-harness.iphone-preview.reload"


def requested():
    """Only honor a notification with a private, empty request for this PID."""
    try:
        info = request_path(os.getpid()).lstat()
    except OSError:
        return False
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and not info.st_size)


def parse_layout(value):
    # Accept old watcher handoffs but discard saved phone slots. A new
    # receiver always gets its own choice and confirmation.
    slot = r"(?:-|[A-F0-9]{4})(?:\.[0-9a-f]{12})?"
    if not re.fullmatch(rf"[0-9]{{1,4}}:[tg]:{slot}(?:,{slot})*", value):
        return None
    position, view, slots = value.split(":")
    slots = [item.partition(".")[0] for item in slots.split(",")]
    if int(position) >= len(slots):
        return None
    return int(position), view == "g", slots


def request_path(pid):
    return Path(tempfile.gettempdir()) / f"bettermirroring-reload-{pid}"


@contextmanager
def request_layout(pid):
    path = request_path(pid)
    path.touch(mode=0o600, exist_ok=False)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def save_if_requested(board):
    path = request_path(os.getpid())
    if not requested():
        return
    slots = [p.session.name.split()[-1] if p.session and not p.session.stopping else "-" for p in board.panes]
    view = "g" if board.in_grid else "t"
    value = f"{board.panes.index(board.current)}:{view}:{','.join(slots)}"
    try:
        with open(path, "r+b", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
            if os.fstat(stream.fileno()).st_uid == os.getuid() and not stream.read(1):
                stream.write(value.encode("ascii"))
    except OSError:
        pass  # An unavailable handoff must never prevent shutdown.
