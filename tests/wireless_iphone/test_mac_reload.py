"""Development reloads exchange tab layout only. No app or system actions."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import ROOT
sys.path.insert(0, str(ROOT / "mac"))

import reload_state
from dev_watch import changes


class ReloadTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Mac reload requests require POSIX file ownership and permissions")
    def test_only_explicit_reload_gets_layout_and_never_pins_or_targets(self):
        session = SimpleNamespace(name="BetterMirroring A123", pin="1234", stopping=False)
        first = SimpleNamespace(session=session, device="test phone", phone=SimpleNamespace(slot="aa88bb99cc11"))
        setup = SimpleNamespace(session=None, phone=SimpleNamespace(slot="bb99cc11dd22"))
        board = SimpleNamespace(panes=[first, setup], current=setup, in_grid=False)
        with tempfile.TemporaryDirectory() as folder, patch("reload_state.tempfile.gettempdir", return_value=folder):
            path = reload_state.request_path(os.getpid())
            self.assertFalse(reload_state.requested())
            reload_state.save_if_requested(board)
            self.assertFalse(path.exists())
            with reload_state.request_layout(os.getpid()):
                self.assertTrue(reload_state.requested())
                reload_state.save_if_requested(board)
                self.assertFalse(reload_state.requested())
                self.assertEqual(path.read_text(), "1:t:A123,-")
            self.assertFalse(path.exists())
            path.symlink_to(Path(folder) / "missing")
            self.assertFalse(reload_state.requested())

    def test_layout_parser_discards_saved_targets_and_rejects_invalid_layouts(self):
        for layout in ("1:t:A123,-", "1:t:A123.aa88bb99cc11,-.bb99cc11dd22"):
            self.assertEqual(reload_state.parse_layout(layout), (1, False, ["A123", "-"]))
        for bad in ("", "2:t:A123", "0:g:name", "-1:t:A123", "0:t:A123,"):
            self.assertIsNone(reload_state.parse_layout(bad))

    def test_watcher_coalesces_edits_and_ignores_unrelated_files(self):
        with tempfile.TemporaryDirectory() as root:
            mac = Path(root) / "mac"
            shared = mac.parent / "shared"
            mac.mkdir()
            shared.mkdir()
            edits = iter([(mac / "README.md", "ignored"), (mac / "preview.py", "one"),
                          (mac / "preview.py", "two"), (shared / "airplay.py", "three"), None,
                          (mac / "cloud_viewer.js", "four"), None])
            def save(_):
                edit = next(edits)
                if edit:
                    edit[0].write_text(edit[1])
            watch = changes(mac, save)
            self.assertEqual(next(watch), ["airplay.py", "preview.py"])
            self.assertEqual(next(watch), ["cloud_viewer.js"])
