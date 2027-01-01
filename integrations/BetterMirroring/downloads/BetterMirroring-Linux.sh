#!/bin/sh
# Use the packaged Linux receiver without replacing an existing CLI installation.
set -eu
if [ "$(uname -s)" != Linux ]; then
    echo 'Use the Linux launcher on Linux.' >&2
    exit 1
fi
export PATH="$PATH:$HOME/.local/bin"
if ! command -v uv >/dev/null; then
    echo 'Install uv from https://docs.astral.sh/uv/ and try again.' >&2
    exit 1
fi
case "${1-}" in
    --prepare) ;;
    ''|--no-browser) set -- iphone preview "$@" ;;
    *) echo 'Usage: sh BetterMirroring-Linux.sh [--no-browser | --prepare]' >&2; exit 2 ;;
esac

# Keep a verified copy so the preview and optional agent commands use the same build.
revision=47b19f83937e0d69943b68c5052ddd7064d55a05
checksum=97525d0c98e5e6c6aa1f12f6cb77d95d560e63246863535d38544fb4cbc4e6b4
case "${XDG_CACHE_HOME:-}" in
    /*) cache="$XDG_CACHE_HOME" ;;
    *) cache="$HOME/.cache" ;;
esac
cache="$cache/phone-harness/BetterMirroring"
archive="$cache/$revision.zip"
umask 077
mkdir -p "$cache"
verify() {
    printf '%s  %s\n' "$checksum" "$1" | sha256sum -c - >/dev/null
}
if [ ! -f "$archive" ]; then
    tmp=$(mktemp "$cache/.download.XXXXXXXX")
    trap 'rm -f "$tmp"' EXIT
    trap 'exit 1' HUP INT TERM
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
        "https://github.com/phone-harness/phone-harness/archive/$revision.zip" -o "$tmp"
    verify "$tmp"
    mv "$tmp" "$archive"
else
    verify "$archive" || { echo "Remove $archive and retry." >&2; exit 1; }
fi
if [ "${1-}" = --prepare ]; then
    printf '%s\n' "$archive"
    exit 0
fi
exec uv tool run --python 3.12 --from "$archive" phone-harness "$@"
