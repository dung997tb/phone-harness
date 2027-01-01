"""Receiver tests use the isolated dependencies declared in receiver.py."""
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

if any(find_spec(name) is None for name in ("aiohttp", "av", "PIL", "pylibairplay")):
    raise unittest.SkipTest("Receiver dependencies are not installed")

# Both builds load the shared modules and their own local modules by name.
ROOT = Path(__file__).resolve().parents[2] / "integrations" / "BetterMirroring"
sys.path[:0] = [str(ROOT / "shared"), str(ROOT / "windows"), str(ROOT / "linux"), str(ROOT)]
