# Build BetterMirroring from source

Build on the OS you want to use. Install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and Git. The first build downloads Python 3.12 and the build dependencies.

```sh
git clone https://github.com/phone-harness/phone-harness.git
cd phone-harness
```

For a particular release, check out the build commit in its [release notes](https://github.com/phone-harness/phone-harness/releases)
before running the commands below. The original `0.3.4` tag predates the desktop packaging scripts.

## macOS · Apple Silicon

```sh
sh integrations/BetterMirroring/mac/build.sh --dmg
```

Open `dist/BetterMirroring.dmg`. This command builds and tests the app without
changing an existing installation. To install directly into `~/Applications`
instead, follow the [Mac guide](../mac/README.md#open-bettermirroring).

## Windows · x64

Install [Inno Setup 6](https://jrsoftware.org/isinfo.php) in its default location
or put `ISCC.exe` on your PATH. Run in PowerShell from the repository root.

```powershell
uv run --no-project --python 3.12 python integrations/BetterMirroring/release/build.py
```

Run `dist\BetterMirroring-Setup.exe`. The [Windows viewer](../windows/README.md) uses Chrome.

## Linux · x64

CI builds on Ubuntu 22.04. On Ubuntu, install the build tools first.

```sh
sudo apt-get install curl desktop-file-utils
uv run --no-project --python 3.12 python integrations/BetterMirroring/release/build.py
./dist/BetterMirroring.AppImage
```

The [Linux viewer](../linux/README.md) uses Chromium or Chrome. Without FUSE,
add `--appimage-extract-and-run` when launching. Bluetooth control requires BlueZ.

## Source launchers

To use a pinned source archive, unzip the [Mac](../downloads/BetterMirroring-macOS.zip?raw=1),
[Windows](../downloads/BetterMirroring-Windows.zip?raw=1) or
[Linux](../downloads/BetterMirroring-Linux.zip?raw=1) launcher
and run its command from the extracted folder with `uv` installed. Each launcher
downloads and checks a pinned source archive on first use.

| OS | Command | Result |
| --- | --- | --- |
| Mac | `sh BetterMirroring-macOS.command` | Builds the app in `~/Applications` if missing |
| Windows | `.\BetterMirroring-Windows.cmd` | Opens the preview |
| Linux | `sh BetterMirroring-Linux.sh` | Opens the preview |

## Releases

The [GitHub workflow](../../../.github/workflows/bettermirroring.yml) builds
and smoke-tests each package on its own OS. Publishing a GitHub release with
this workflow attaches all three packages and `BetterMirroring-SHA256SUMS.txt`
after the builds pass. Pull requests and manual test runs only produce CI artifacts.

Mac builds are ad hoc signed and unnotarized. Windows installers are unsigned.
The OS may warn or block first launch. Checksums let you compare a download
with the published files. They do not verify the publisher’s identity.
