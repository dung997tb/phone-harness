"""Build a Windows installer or Linux AppImage on the matching x64 host."""
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
BM = HERE.parent
ROOT = BM.parents[1]
DIST = ROOT / "dist"
WINDOWS = sys.platform == "win32"


def run(*cmd):
    subprocess.run(cmd, check=True, cwd=ROOT)


def build(tmp):
    windows = BM / "windows"
    requirements = windows / "receiver.py" if WINDOWS else BM / "linux/linux_receiver.py"
    # Reuse the pinned receiver dependencies and keep build tools out of the user's CLI.
    uv = ["uv", "run", "--isolated", "--no-project", "--python", "3.12",
          "--with-requirements", requirements, "--with", "pyinstaller==6.22.3"]
    options = []
    for folder in (windows, BM / "shared", BM / "linux"):
        options.extend(["--paths", folder])
    for asset in ("index.html", "watch.js", "workspace.js"):
        options.extend(["--add-data", str(windows / asset) + ":."])
    if WINDOWS:
        run("uv", "run", "--isolated", "--no-project", "--python", "3.12", "--with",
            "resvg-py==0.5.0", "--with", "pillow==13.0.0", "python", "-c",
            "import resvg_py, sys, io; from PIL import Image; "
            "Image.open(io.BytesIO(resvg_py.svg_to_bytes(svg_path=sys.argv[1]))).save(sys.argv[2])",
            BM / "mac/icon.svg", tmp / "icon.ico")
        # A console bootloader preserves the binary stdin/stdout pipes used by receiver workers.
        options.extend(["--hide-console", "hide-early", "--icon", tmp / "icon.ico",
                        "--collect-submodules", "winrt", "--exclude-module", "linux_receiver"])
    else:
        options.extend(["--collect-submodules", "dbus_fast", "--exclude-module", "windows_ble",
                        "--exclude-module", "linux_ocr"])
    run(*uv, "python", "-m", "PyInstaller", "--onedir", "--name", "BetterMirroring",
        "--workpath", tmp / "work", "--distpath", tmp / "app", "--specpath", tmp,
        "--collect-submodules", "zeroconf", "--exclude-module", "tkinter", "--noupx",
        *options, HERE / "desktop.py")
    app = tmp / "app/BetterMirroring"
    if WINDOWS:
        version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        compiler = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
        run(app / "BetterMirroring.exe", "--self-test")
        run(compiler, f"/DVersion={version}", f"/DStage={tmp}", f"/O{DIST}", HERE / "windows.iss")
    else:
        run("bash", HERE / "appimage.sh", tmp)


if __name__ == "__main__":
    if sys.platform not in ("win32", "linux") or platform.machine().lower() not in ("amd64", "x86_64"):
        sys.exit("Build on x64 Windows or Linux. On Apple Silicon, use mac/build.sh --dmg.")
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bettermirroring-") as tmp:
        build(Path(tmp))
