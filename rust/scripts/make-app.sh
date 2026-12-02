#!/bin/sh
# Assemble an unsigned macOS app bundle from the release build:
#   rust/target/dist/Rubban Rust.app
# It holds the desktop app, rub, rub-hook, rub-status and the board build, so it can run this
# computer's server or (app menu: "Connect to another computer…") show another computer's board.
# Resources also holds the licence files (scripts/third-party-licenses.py; needs python3).
#
#   RUBBAN_STATIC_SRC  the built board (default: ../src/rubban/service/static, built by
#                      scripts/build-board.sh)
#   RUBBAN_ICNS        an .icns file for the app icon (default: the board's mark, drawn here)
#   RUBBAN_SIGN_ID     a signing identity (hardened runtime); without it the bundle is signed ad hoc
#
# The programs are built into their own folder (target/app) with the builder's home folder
# written as "~" and this checkout as "rust" in every path the compiler records, so the bundle
# names no one and no folder of theirs.
set -eu
cd "$(dirname "$0")/.."
static="${RUBBAN_STATIC_SRC:-../src/rubban/service/static}"
[ -f "$static/index.html" ] || { echo "no board build at $static (build the board first)" >&2; exit 1; }
RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=$HOME=~ --remap-path-prefix=$PWD=rust" cargo build --release --locked --target-dir target/app
built="target/app/release"
version=$(sed -n 's/^version *= *"\(.*\)"/\1/p' Cargo.toml | head -1)
[ -n "$version" ] || { echo "no version found in Cargo.toml" >&2; exit 1; }
arch=$(uname -m)
app="target/dist/Rubban Rust.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
for bin in rubban-desktop rub rub-hook rub-status; do
    cp "$built/$bin" "$app/Contents/MacOS/$bin"
    if strings "$app/Contents/MacOS/$bin" | grep -qF -e "$HOME" -e "${PWD#"$HOME"/}"; then
        echo "$bin still names the builder's home folder or this checkout's" >&2
        exit 1
    fi
done
cp -R "$static" "$app/Contents/Resources/static"
# Licences travel inside the app: Rubban's own, and the texts of every crate compiled into it.
cp ../LICENSE ../NOTICE ../THIRD-PARTY-NOTICES.md "$app/Contents/Resources/"
python3 scripts/third-party-licenses.py > "$app/Contents/Resources/THIRD-PARTY-LICENSES.txt"
if [ -n "${RUBBAN_ICNS:-}" ] && [ -f "$RUBBAN_ICNS" ]; then
    cp "$RUBBAN_ICNS" "$app/Contents/Resources/Rubban.icns"
else
    # The board's mark, drawn by the desktop app itself (rubban-desktop --icon-png).
    iconset="target/app/Rubban.iconset"
    rm -rf "$iconset" && mkdir -p "$iconset"
    for size in 16 32 128 256 512; do
        "$built/rubban-desktop" --icon-png "$size" "$iconset/icon_${size}x${size}.png"
        "$built/rubban-desktop" --icon-png "$((size * 2))" "$iconset/icon_${size}x${size}@2x.png"
    done
    iconutil -c icns "$iconset" -o "$app/Contents/Resources/Rubban.icns"
fi
icon="<key>CFBundleIconFile</key><string>Rubban</string>"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>Rubban</string>
    <key>CFBundleDisplayName</key><string>Rubban</string>
    <key>CFBundleIdentifier</key><string>io.github.rubban.desktop.rust</string>
    <key>CFBundleExecutable</key><string>rubban-desktop</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>${version}</string>
    <key>CFBundleVersion</key><string>${version}</string>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoadsInWebContent</key><true/>
        <key>NSAllowsLocalNetworking</key><true/>
    </dict>
    ${icon}
</dict>
</plist>
PLIST
if [ -n "${RUBBAN_SIGN_ID:-}" ]; then
    codesign --force --deep --options runtime --timestamp --sign "$RUBBAN_SIGN_ID" "$app"
else
    codesign --force --deep --sign - "$app"
fi
zip="Rubban-Rust-macos-$arch.zip"
(cd target/dist && rm -f "$zip" && ditto -c -k --keepParent "Rubban Rust.app" "$zip")
echo "$app"
