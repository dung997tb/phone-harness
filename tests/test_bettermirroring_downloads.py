"""Exercise the download wrappers offline. Never run a real receiver."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile


BM = Path(__file__).resolve().parents[1] / "integrations" / "BetterMirroring"
DOWNLOADS = BM / "downloads"
SCRIPTS = ("BetterMirroring-macOS.command", "BetterMirroring-Windows.cmd", "BetterMirroring-Linux.sh")


class Downloads(unittest.TestCase):
    def test_both_readmes_offer_the_latest_packages_and_source_builds(self):
        latest = "https://github.com/phone-harness/phone-harness/releases/latest/download/"
        assets = {"macOS": "BetterMirroring.dmg", "Windows": "BetterMirroring-Setup.exe",
                  "Linux": "BetterMirroring.AppImage"}
        guide = BM / "release" / "README.md"
        self.assertTrue(guide.is_file())
        for base in (BM.parents[1], BM):
            readme = (base / "README.md").read_text(encoding="utf-8")
            for platform, asset in assets.items():
                with self.subTest(base=base, platform=platform):
                    button = f'alt="Download BetterMirroring for {platform}">]({latest}{asset})'
                    self.assertEqual(readme.count(button), 1)
            self.assertIn(f"[Build from source]({guide.relative_to(base).as_posix()})", readme)
        self.assertIn(f"[Checksums]({latest}BetterMirroring-SHA256SUMS.txt)",
                      (BM / "README.md").read_text(encoding="utf-8"))

    def test_agent_setup_links_to_the_launchers_it_runs(self):
        root = BM.parents[1]
        mac = (root / "onboarding.md").read_text(encoding="utf-8")
        install = (root / "install.md").read_text(encoding="utf-8")
        older_cli = install.split("### Older CLI", 1)[1].split("\n## ", 1)[0]
        for script in SCRIPTS:
            with self.subTest(script=script):
                on_mac = script.endswith(".command")
                guide = mac if on_mac else older_cli
                package = (DOWNLOADS / script).with_suffix(".zip")
                self.assertIn(f"({package.relative_to(root).as_posix()}?raw=1)", guide)
                self.assertIn(script if on_mac else f"{script} --prepare", guide)

    def test_downloads_are_current_and_use_one_source_revision(self):
        readme = (BM / "README.md").read_text(encoding="utf-8")
        pins = set()
        for script in SCRIPTS:
            with self.subTest(script=script):
                file = DOWNLOADS / script
                source = file.read_text(encoding="utf-8")
                pins.add((re.search(r"=([a-f0-9]{40})\b", source)[1],
                          re.search(r"=([a-f0-9]{64})\b", source)[1]))
                self.assertIn("https://github.com/phone-harness/phone-harness/archive/", source)
                package = file.with_suffix(".zip")
                self.assertIn(f"(downloads/{package.name}?raw=1)", readme)
                with zipfile.ZipFile(package) as archive:
                    self.assertEqual(archive.namelist(), [script])
                    self.assertTrue((archive.getinfo(script).external_attr >> 16) & 0o100)
                    expected = source.replace("\n", "\r\n") if file.suffix == ".cmd" else source
                    self.assertEqual(archive.read(script), expected.encode("utf-8"))
        self.assertEqual(len(pins), 1)

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Windows or Linux launcher")
    def test_prepare_checks_cached_archive_and_never_starts_viewer(self):
        windows = sys.platform == "win32"
        original = DOWNLOADS / (SCRIPTS[1] if windows else SCRIPTS[2])
        with tempfile.TemporaryDirectory(prefix="visitor home ") as folder:
            home = Path(folder)
            script = home / original.name
            contents = original.read_text(encoding="utf-8")
            pin = re.search(r"=([a-f0-9]{40})\b", contents)[1]
            archive = home / "phone-harness" / "BetterMirroring" / (pin + ".zip")
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b"local fixture")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            if windows:
                # Use a local URI to cover first run and cleanup without any network access.
                url = "https://github.com/phone-harness/phone-harness/archive/"
                self.assertIn(url, contents)
                fixture = home / (pin + ".zip")
                fixture.write_bytes(archive.read_bytes())
                contents = contents.replace(url, home.as_uri().replace("%", "%%") + "/")
            script.write_text(re.sub(r"=[a-f0-9]{64}\b", "=" + digest, contents), encoding="utf-8")
            env = dict(os.environ, LOCALAPPDATA=folder, XDG_CACHE_HOME=folder, HOME=folder,
                       PATH=folder + os.pathsep + os.environ["PATH"])
            if windows:
                # The launcher's prerequisite check only needs this file to exist.
                (home / "uv.exe").touch()
                command = ["cmd.exe", "/d", "/c", script.name]
            else:
                uv = home / "uv"
                uv.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > invoked\n')
                uv.chmod(0o755)
                command = ["sh", script.name]

            def run(*args):
                return subprocess.run([*command, *args], env=env, cwd=home, capture_output=True,
                                      stdin=subprocess.DEVNULL, text=True, timeout=20)

            prepared = run("--prepare")
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            self.assertEqual(prepared.stdout.strip().strip('"'), str(archive))
            self.assertFalse((home / "invoked").exists())
            if windows:
                archive.unlink()
                fresh = run("--prepare")
                self.assertEqual(fresh.returncode, 0, fresh.stderr)
                self.assertEqual(archive.read_bytes(), fixture.read_bytes())
                archive.unlink()
                fixture.write_bytes(b"damaged download")
                self.assertNotEqual(run("--prepare").returncode, 0)
                self.assertFalse(list(archive.parent.iterdir()))
            else:
                self.assertEqual(run("--no-browser").returncode, 0)
                self.assertEqual((home / "invoked").read_text().splitlines(),
                                 ["tool", "run", "--python", "3.12", "--from", str(archive),
                                  "phone-harness", "iphone", "preview", "--no-browser"])
                (home / "invoked").unlink()
            archive.write_bytes(b"damaged")
            self.assertNotEqual(run("--prepare").returncode, 0)
            self.assertFalse((home / "invoked").exists())

    @unittest.skipUnless(sys.platform == "darwin", "Mac installer")
    def test_mac_leaves_existing_app_alone_before_fetching(self):
        with tempfile.TemporaryDirectory() as home:
            app = Path(home) / "Applications" / "BetterMirroring.app"
            app.mkdir(parents=True)
            result = subprocess.run(["sh", DOWNLOADS / SCRIPTS[0]], text=True, capture_output=True,
                                    env=dict(os.environ, HOME=home, PATH="/usr/bin:/bin"), timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(str(app), result.stdout)
            self.assertFalse(list(app.iterdir()))
