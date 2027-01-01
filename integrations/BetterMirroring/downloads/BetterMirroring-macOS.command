#!/bin/sh
# Install the Mac app from the reviewed BetterMirroring source.
set -eu
if [ "$(uname -s)" != Darwin ]; then
    echo 'Use the macOS installer on a Mac.' >&2
    exit 1
fi
# Keep an existing installation and any active sessions intact.
for app in "$HOME/Applications/BetterMirroring.app" /Applications/BetterMirroring.app; do
    if [ -e "$app" ] || [ -L "$app" ]; then
        echo "BetterMirroring already exists at $app. Left it untouched."
        exit 0
    fi
done

export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v uv >/dev/null; then
    echo 'Install uv from https://docs.astral.sh/uv/ and try again.' >&2
    exit 1
fi
revision=47b19f83937e0d69943b68c5052ddd7064d55a05
checksum=97525d0c98e5e6c6aa1f12f6cb77d95d560e63246863535d38544fb4cbc4e6b4
tmp=$(mktemp -d "${TMPDIR:-/tmp}/bettermirroring-install.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
cd "$tmp"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
    "https://github.com/phone-harness/phone-harness/archive/$revision.zip" -o source.zip
printf '%s  source.zip\n' "$checksum" | shasum -a 256 -c -
unzip -q source.zip
cd "phone-harness-$revision"
sh integrations/BetterMirroring/mac/build.sh
echo 'Open BetterMirroring from Applications when you want to mirror your phone.'
