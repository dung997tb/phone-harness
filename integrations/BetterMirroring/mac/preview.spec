# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import tomllib
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH)
name = "BetterMirroring"
version = tomllib.loads((root.parents[2] / "pyproject.toml").read_text())["project"]["version"]
a = Analysis([str(root / "preview.py")], pathex=[str(root.parent / "shared"), str(root.parents[2] / "src")],
             datas=[(str(root / "artwork"), "artwork"), (str(root / "cloud_viewer.js"), ".")],
             hiddenimports=collect_submodules("zeroconf"), excludes=["tkinter"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=False)
coll = COLLECT(exe, a.binaries, a.datas, name=name)
app = BUNDLE(coll, name=name + ".app", bundle_identifier="com.phone-harness.iphone-preview",
             icon=str(Path(DISTPATH) / "build" / "icon.png"),
             info_plist={
                 "CFBundleDisplayName": name,
                 "CFBundleShortVersionString": version,
                 "CFBundleVersion": version,
                 "NSHighResolutionCapable": True,
                 "NSLocalNetworkUsageDescription": "Receive your iPhone screen on this Mac over AirPlay.",
                 "NSBonjourServices": ["_airplay._tcp"],
                 "NSBluetoothAlwaysUsageDescription": "Send clicks, drags and keystrokes to your paired iPhone.",
             })
