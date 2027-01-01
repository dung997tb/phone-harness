"""Opt-in local transport. Never fall back to a cloud phone or a different session."""
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from .remote import Remote
from .transport import Unsupported


START = ("Run 'phone-harness iphone start' for BetterMirroring. Pair via Bluetooth and "
         "choose the receiver in Control Center > Screen Mirroring (AirPlay).")


def _record_preview_exit(code):
    # The receiver can't record its own native crash. Keep only the last
    # unexpected launcher exit, never stdout, stderr or command arguments.
    try:
        folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "phone-harness"
        folder.mkdir(parents=True, exist_ok=True)
        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (folder / "preview-last-exit.log").write_text(f"{when} exit={code}\n", encoding="utf-8")
    except OSError:
        pass


def run_receiver(action, *, no_browser=False):
    """Resolve the receiver from the installed wheel or a source checkout."""
    if sys.platform not in ("win32", "linux"):
        raise RuntimeError("The local Bluetooth receiver requires Windows or Linux.")
    linux = sys.platform == "linux"
    if no_browser and (not linux or action != "preview"):
        raise ValueError("--no-browser requires Linux preview.")
    host = "Linux" if linux else "Windows"
    filename = "linux_receiver.py" if linux else "receiver.py"
    uv = shutil.which("uv")
    if not uv:
        print(f"Install uv to run the {host} iPhone receiver.", file=sys.stderr)
        return 1
    package = Path(__file__).resolve().parent
    script = package / "wireless_iphone" / filename
    if not script.is_file() and package.parent.name == "src":
        script = package.parent.parent / "integrations" / "BetterMirroring" / host.lower() / filename
    if not script.is_file():
        print(f"This installation is missing the {host} iPhone receiver. Reinstall Phone Harness.",
              file=sys.stderr)
        return 1
    # Keep platform-specific media, OCR and Bluetooth dependencies out of the CLI.
    command = [uv, "run", "--no-project", "--python", "3.12", "--script", str(script), action]
    if no_browser:
        command.append("--no-browser")
    if not linux and action == "start":
        command.append("--touch")
    try:
        # Check the original stream because the CLI wraps sys.stderr even under pythonw.
        options = {}
        if not linux and action == "preview" and sys.__stderr__ is None:
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        code = subprocess.run(command, **options).returncode
        if not linux and action == "preview" and code:
            _record_preview_exit(code)
        return code
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        print(f"Could not start the {host} iPhone receiver: {exc}", file=sys.stderr)
        return 1


def doctor():
    """Check the selected phone without advertising or sending input."""
    host = "Linux" if sys.platform == "linux" else "Windows"
    try:
        state = Wireless()._op("session.state", timeout=2)
    except RuntimeError as error:
        print(f"  [FAIL] {host} iPhone: {error}", flush=True)
        run_receiver("doctor")
        return 1
    if state != "ready":
        print("  [FAIL] Check Bluetooth and Screen Mirroring on the same iPhone.")
        return 1
    print(f"  [PASS] {host} iPhone connected via Bluetooth and Screen Mirroring.")
    return 0


class Wireless(Remote):
    name = "wireless"

    def __init__(self):
        if sys.platform == "linux":
            base = Path(os.environ.get("XDG_STATE_HOME", ""))
            root = (base if base.is_absolute() else Path.home() / ".local/state") / "phone-harness"
        else:
            root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "phone-harness"
        try:
            endpoint = json.loads((root / "wireless-session.json").read_text(encoding="utf8"))
            self.port = int(endpoint["port"])
            self.session_id = endpoint["id"]
            token = endpoint["token"]
            if (not 0 < self.port < 65536 or not re.fullmatch(r"[0-9a-f]{24}", self.session_id)
                    or not re.fullmatch(r"[A-Za-z0-9_-]+", token)):
                raise ValueError()
            super().__init__(f"http://127.0.0.1:{self.port}/sessions/{self.session_id}", token)
        except (OSError, KeyError, ValueError, TypeError):
            raise RuntimeError(START) from None

    def _call(self, method, path, body=None, timeout=60):
        # No redirects, proxies or account headers on this loopback connection.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, "/sessions/" + self.session_id + path,
                         json.dumps(body) if body else None,
                         {"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
            response = conn.getresponse()
            data = json.loads(response.read(16 * 1024 * 1024))
            if not isinstance(data, dict) or (response.status == 200 and
                    ("result" if path == "/op" else "ops") not in data):
                raise ValueError("Invalid receiver response")
        except (OSError, ValueError, http.client.HTTPException):
            raise RuntimeError("Local iPhone connection closed. " + START) from None
        finally:
            conn.close()
        if response.status != 200:
            raise RuntimeError(data.get("error", "Local phone access expired."))
        return data

    def send(self, op, **kw):
        if not self.supports(op):
            raise Unsupported(f"The wireless iPhone does not support {op!r}")
        return super().send(op, **kw)

    def _session_detail(self):
        host = "Linux" if sys.platform == "linux" else "Windows"
        return f"Personal iPhone via BetterMirroring on {host}"
