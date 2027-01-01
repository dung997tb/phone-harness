"""Windows preview profiles. Keep transport identifiers out of the UI and logs."""
from hashlib import sha256
import json
import os
import re
import secrets
import tempfile


def peer_key(peer):
    return sha256(peer.encode("utf-8")).hexdigest()


class Directory:
    def __init__(self, path=None):
        self.path = path
        self.saved = {}
        self.sessions = {}
        self.read_error = False
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            for key, item in data.items():
                if not re.fullmatch("[0-9a-f]{24}", key) or not isinstance(item, dict):
                    raise ValueError
                label = self.label(item.get("name"))
                fingerprint = item.get("bluetooth", "")
                if not isinstance(fingerprint, str) or (fingerprint and
                        (not re.fullmatch("[0-9a-f]{64}", fingerprint) or self.find(fingerprint))):
                    raise ValueError
                self.saved[key] = {"name": label, "bluetooth": fingerprint}
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            self.saved.clear()
            self.read_error = True

    def label(self, name, exclude=None):
        name = name.strip() if isinstance(name, str) else ""
        if not name.isprintable() or not 1 <= len(name) <= 40:
            raise ValueError("Use a name with 1 to 40 printable characters.")
        if any(key != exclude and p["name"].casefold() == name.casefold()
               for key, p in self.saved.items()):
            raise ValueError("That name is already in Devices.")
        return name

    def write(self, updated):
        if self.read_error:
            raise ValueError("Windows couldn’t read your saved phones. The original file was left alone.")
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(updated, f)
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        self.saved = updated

    def find(self, fingerprint):
        return next((k for k, p in self.saved.items() if p["bluetooth"] == fingerprint), None)

    def owner(self, key):
        return next((s for s, k in self.sessions.items() if k == key), None)

    def expected(self, slot):
        return self.saved.get(self.sessions.get(slot), {}).get("bluetooth", "")

    def public(self):
        return [{"id": key, "name": item["name"], "control": bool(item["bluetooth"]),
                 "slot": self.owner(key)} for key, item in self.saved.items()]

    def reconnect(self, slot, key):
        if not isinstance(key, str) or key not in self.saved:
            raise ValueError("That phone is no longer saved.")
        if self.owner(key) is not None or slot in self.sessions:
            raise ValueError("This phone already has a tab.")
        self.sessions[slot] = key

    def save(self, slot, name, peer):
        label = self.label(name)
        fingerprint = peer_key(peer) if peer else ""
        if slot in self.sessions or (fingerprint and self.find(fingerprint)):
            raise ValueError("This phone is already saved.")
        key = secrets.token_hex(12)
        self.write({**self.saved, key: {"name": label, "bluetooth": fingerprint}})
        self.sessions[slot] = key

    def edit(self, key, name, remove=False):
        if not isinstance(key, str) or key not in self.saved:
            raise ValueError("That phone is no longer saved.")
        updated = self.saved.copy()
        if remove:
            if self.owner(key) is not None:
                raise ValueError("Stop the session before removing this phone.")
            del updated[key]
        else:
            updated[key] = {**updated[key], "name": self.label(name, key)}
        self.write(updated)

    def associate(self, slot, peer):
        """Only called after the user verifies the Bluetooth target and video."""
        fingerprint = peer_key(peer)
        key = self.sessions.get(slot)
        other = self.find(fingerprint)
        if other:
            if self.owner(other) not in (None, slot) or key not in (None, other):
                raise ValueError("This Bluetooth connection belongs to another saved phone.")
            self.sessions[slot] = other
        elif key:
            if self.expected(slot):
                raise ValueError("The saved Bluetooth target is unavailable.")
            self.write({**self.saved, key: {**self.saved[key], "bluetooth": fingerprint}})
