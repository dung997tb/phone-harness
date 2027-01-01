#!/usr/bin/env bash
# Called from the repo root by build.py. Neither building nor testing needs FUSE.
set -euo pipefail
stage=$1
fetch() {
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$1" -o "$stage/$2"
    printf '%s  %s\n' "$3" "$stage/$2" | sha256sum -c -
    chmod +x "$stage/$2"
}
fetch https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
    appimagetool ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
fetch https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
    runtime 2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

app="$stage/AppDir"
mkdir -p "$app/usr"
mv "$stage/app/BetterMirroring" "$app/usr/bin"
cp integrations/BetterMirroring/mac/icon.svg "$app/BetterMirroring.svg"
cat > "$app/BetterMirroring.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=BetterMirroring
Icon=BetterMirroring
Exec=BetterMirroring
Categories=Utility;
Terminal=false
DESKTOP
cat > "$app/AppRun" <<'RUN'
#!/bin/sh
exec "$APPDIR/usr/bin/BetterMirroring" "$@"
RUN
chmod +x "$app/AppRun"
image="$stage/BetterMirroring.AppImage"
ARCH=x86_64 "$stage/appimagetool" --appimage-extract-and-run --no-appstream \
    --runtime-file "$stage/runtime" "$app" "$image"
"$image" --appimage-extract-and-run --self-test
mv "$image" dist/
