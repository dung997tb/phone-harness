"""Opt-in macOS development loop for the single installed BetterMirroring app."""
from pathlib import Path
import subprocess
import sys
import time


MAC = Path(__file__).resolve().parent
APP = Path.home() / "Applications" / "BetterMirroring.app"
BUNDLE_ID = "com.phone-harness.iphone-preview"


def sources(mac):
    """Watch only packaged code, assets and the package definition."""
    files = [*mac.glob("*.py"), *mac.glob("artwork/*.svg"), *mac.parent.glob("shared/*.py"),
             mac / "preview.spec", mac / "icon.svg", mac / "cloud_viewer.js"]
    result = {}
    for path in files:
        if path.name == "dev_watch.py":
            continue
        try:
            result[path] = path.read_bytes()
        except FileNotFoundError:  # Atomic save or a deleted source file.
            pass
    return result


def changes(mac, pause=time.sleep):
    previous = sources(mac)
    while True:
        pause(.5)
        current = sources(mac)
        if current == previous:
            continue
        # Coalesce editor saves. Also catch changes made during a build.
        pause(.8)
        if current != sources(mac):
            continue
        changed = [p.name for p in current.keys() | previous.keys() if current.get(p) != previous.get(p)]
        previous = current
        yield sorted(changed)


def quit_installed():
    from AppKit import NSRunningApplication
    from Foundation import NSDate, NSDistributedNotificationCenter, NSRunLoop
    from reload_state import RELOAD_NOTIFICATION, request_layout, parse_layout

    # Ask the native app to shut down normally so each Bonjour announcement
    # is withdrawn. Never signal a process by name or force-quit on timeout.
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID)
    targets = [app for app in apps if app.bundleURL() and Path(app.bundleURL().path()) == APP]
    for app in targets:
        with request_layout(app.processIdentifier()) as handoff:
            # A normal system Quit request can be accepted without reaching
            # AppKit. Prefer the app's own main-thread shutdown handler.
            NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(
                RELOAD_NOTIFICATION, str(app.processIdentifier()), None, True)
            legacy = time.monotonic() + 2
            deadline = time.monotonic() + 20
            while not app.isTerminated():
                if legacy and time.monotonic() >= legacy:
                    legacy = None
                    if not handoff.stat().st_size:
                        app.terminate()
                if time.monotonic() >= deadline:
                    raise SystemExit("BetterMirroring is still running. Keeping the current installation.")
                NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.1))
            layout = handoff.read_text()
            if parse_layout(layout):
                print(layout)


def watch(mac=MAC):
    import fcntl

    # A second watcher must not launch a second install for the same save.
    with (mac / "dev_watch.py").open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("This checkout is already being watched.")
        print(f"Watching {mac.parent} for BetterMirroring changes. Press Ctrl-C to stop.")
        for files in changes(mac):
            print("Rebuilding after changes to", ", ".join(files))
            result = subprocess.run([str(mac / "build.sh"), "--reload"])
            if result.returncode:
                print("Reload failed. Watching for the next change.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--quit-installed"]:
        quit_installed()
    else:
        try:
            watch()
        except KeyboardInterrupt:
            pass
