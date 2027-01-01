"""Wrap each launcher for a direct GitHub download, preserving its executable bit."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
LAUNCHERS = ("BetterMirroring-macOS.command", "BetterMirroring-Linux.sh", "BetterMirroring-Windows.cmd")


def package(script):
    # Fixed timestamps and no compression keep these tiny downloads reproducible.
    item = ZipInfo(script.name)
    item.create_system = 3
    item.external_attr = 0o100755 << 16
    text = script.read_text(encoding="utf-8")
    if script.suffix == ".cmd":
        text = text.replace("\n", "\r\n")
    with ZipFile(script.with_suffix(".zip"), "w") as archive:
        archive.writestr(item, text.encode("utf-8"))


if __name__ == "__main__":
    for name in LAUNCHERS:
        package(HERE / name)
