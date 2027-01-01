#!/bin/sh
# Build privately and replace the single per-user installation after verification.
set -eu
cd "$(dirname "$0")/../../.."
mac=integrations/BetterMirroring/mac
run_dev() {
    uv run --isolated --no-project --python 3.12 --with 'pyobjc-framework-Cocoa==13.1' \
        python -u "$mac/dev_watch.py" "$@"
}
run_mac() {
    uv run --isolated --no-project --python 3.12 --with 'pyobjc-framework-WebKit==13.1' \
        --with 'pylibairplay[net]==0.2.0' --with av==19.1.0 --with 'pillow==13.0.0' \
        --with 'pyobjc-framework-CoreBluetooth==13.1' --with 'pyobjc-framework-Quartz==13.1' "$@"
}
case "${1:-}" in
    --watch) run_dev; exit ;;
    --check|--reload|--dmg|"") ;;
    *) echo "Usage: $0 [--check | --watch | --reload | --dmg]" >&2; exit 2 ;;
esac
apps="$HOME/Applications"
target="$apps/BetterMirroring.app"
check_target() {
    if [ -L "$target" ] || { [ -e "$target" ] && [ "$(plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist")" != com.phone-harness.iphone-preview ]; }; then
        echo "Unexpected app or link at $target. Leaving it untouched." >&2
        exit 1
    fi
}
if [ "${1:-}" = "--check" ] || [ "${1:-}" = "--dmg" ]; then
    stage=$(mktemp -d "${TMPDIR:-/tmp}/bettermirroring.XXXXXXXX")
    export PHONE_HARNESS_HOME="$stage/config" PHONE_HARNESS_TELEMETRY=0
else
    mkdir -p "$apps"
    stage=$(mktemp -d "$apps/.bettermirroring.XXXXXXXX")
fi
cleanup() {
    if [ -d "$stage/previous" ] && [ ! -e "$target" ]; then
        mv "$stage/previous" "$target" || return 1
    fi
    rm -rf "$stage"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [ "${1:-}" = "--check" ]; then
    run_mac --with aiohttp==3.14.5 python -m unittest discover -s wireless_iphone -t tests -p 'test_mac_*.py' -v
fi

mkdir "$stage/build"
sips -s format png integrations/BetterMirroring/mac/icon.svg --out "$stage/build/icon.png"
run_mac --with 'pyinstaller==6.22.3' \
    python -m PyInstaller --noconfirm --distpath "$stage" --workpath "$stage/build" \
    integrations/BetterMirroring/mac/preview.spec
bundle="$stage/BetterMirroring.app"
codesign --verify --deep --strict "$bundle"
"$bundle/Contents/MacOS/BetterMirroring" --self-test

if [ "${1:-}" = "--check" ]; then
    echo "BetterMirroring bundle verified."
    exit 0
fi

if [ "${1:-}" = "--dmg" ]; then
    # The release build must never wait on, quit or replace an installed app.
    mkdir -p dist "$stage/volume"
    mv "$bundle" "$stage/volume/"
    ln -s /Applications "$stage/volume/Applications"
    hdiutil create -quiet -format UDZO -volname BetterMirroring \
        -srcfolder "$stage/volume" "$stage/BetterMirroring.dmg"
    hdiutil verify -quiet "$stage/BetterMirroring.dmg"
    mv "$stage/BetterMirroring.dmg" dist/
    exit 0
fi

if [ "${1:-}" = "--reload" ]; then
    check_target
    layout=$(run_dev --quit-installed)
elif pgrep -x BetterMirroring >/dev/null; then
    echo "Build verified. Quit BetterMirroring to finish installing, or press Ctrl-C to cancel."
    while pgrep -x BetterMirroring >/dev/null; do sleep 1; done
fi
check_target
if [ -e "$target" ]; then
    mv "$target" "$stage/previous"
fi
mv "$bundle" "$target"
echo "Installed $target"
if [ "${1:-}" = "--reload" ]; then
    /usr/bin/open "$target" --args --restore-tabs "$layout"
fi
