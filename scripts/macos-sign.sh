#!/bin/sh
# Sign a built macOS app with a Developer ID, have Apple notarise it, and write the zip to publish.
#
#   scripts/macos-sign.sh <path to .app> <zip to write>
#
# The build scripts sign ad hoc; this replaces that signature, so macOS opens a downloaded copy
# without the "unidentified developer" refusal. Nothing here names an identity or an account:
# they come from the environment (docs/releasing.md, "Signing the macOS apps").
#
#   RUBBAN_SIGN_ID          the signing identity (a certificate's SHA-1, or its name)
#   RUBBAN_SIGN_KEYCHAIN    the keychain holding it (optional)
#   RUBBAN_NOTARY_PROFILE   a profile saved with `xcrun notarytool store-credentials`, or instead:
#   NOTARY_KEY_PATH, NOTARY_KEY_ID, NOTARY_ISSUER_ID   an App Store Connect API key
#   RUBBAN_NOTARY_TIMEOUT   how long to wait for Apple (default 20m)
#
# On a build machine with no keychain of its own (the release workflow), give instead:
#   MACOS_CERT_P12, MACOS_CERT_PASSWORD   the certificate and its key, base64 of a .p12
#   NOTARY_KEY, NOTARY_KEY_ID, NOTARY_ISSUER_ID   the API key's text
# They go into a keychain and a folder made for this run and removed when it ends.
#
# Every program and library inside is signed first, each on its own (hardened runtime, Apple's
# timestamp), then the bundle: `codesign --deep` skips what sits in Resources, and Apple refuses
# an app with one unsigned binary in it. The zip is made after the ticket is stapled, so the app
# also opens on a computer that is offline.
set -eu
[ $# -eq 2 ] || { echo "usage: $0 <app> <zip>" >&2; exit 2; }
app=$1
zip=$2
[ -d "$app/Contents" ] || { echo "no app at $app" >&2; exit 1; }
if [ -n "${MACOS_CERT_P12:-}" ]; then
    work=$(mktemp -d)
    keychain="$work/sign.keychain-db"
    before=$(security list-keychains -d user | tr -d '"' | tr '\n' ' ')
    cleanup() {
        # shellcheck disable=SC2086  # the list is one path per word
        security list-keychains -d user -s $before >/dev/null 2>&1 || true
        security delete-keychain "$keychain" >/dev/null 2>&1 || true
        rm -rf "$work"
    }
    trap cleanup EXIT
    lock=$(openssl rand -hex 24)
    printf '%s' "$MACOS_CERT_P12" | base64 --decode > "$work/cert.p12"
    security create-keychain -p "$lock" "$keychain"
    security set-keychain-settings -lut 3600 "$keychain"
    security unlock-keychain -p "$lock" "$keychain"
    security import "$work/cert.p12" -k "$keychain" -P "${MACOS_CERT_PASSWORD:?}" -T /usr/bin/codesign >/dev/null
    security set-key-partition-list -S apple-tool:,apple: -s -k "$lock" "$keychain" >/dev/null
    # shellcheck disable=SC2086
    security list-keychains -d user -s "$keychain" $before
    # Exactly one Developer ID identity, or the .p12 is not the one meant.
    found=$(security find-identity -v -p codesigning "$keychain" | awk '/Developer ID Application/ {print $2}')
    [ "$(printf '%s\n' "$found" | grep -c .)" -eq 1 ] || { echo "MACOS_CERT_P12 must hold exactly one Developer ID Application identity" >&2; exit 1; }
    RUBBAN_SIGN_ID=$found
    RUBBAN_SIGN_KEYCHAIN=$keychain
    if [ -n "${NOTARY_KEY:-}" ]; then
        printf '%s\n' "$NOTARY_KEY" > "$work/key.p8"
        NOTARY_KEY_PATH="$work/key.p8"
    fi
fi
: "${RUBBAN_SIGN_ID:?set RUBBAN_SIGN_ID to the signing identity, or MACOS_CERT_P12}"
if [ -n "${RUBBAN_NOTARY_PROFILE:-}" ]; then
    set -- --keychain-profile "$RUBBAN_NOTARY_PROFILE"
else
    : "${NOTARY_KEY_PATH:?set RUBBAN_NOTARY_PROFILE, or NOTARY_KEY_PATH, NOTARY_KEY_ID and NOTARY_ISSUER_ID}"
    set -- --key "$NOTARY_KEY_PATH" --key-id "${NOTARY_KEY_ID:?}" --issuer "${NOTARY_ISSUER_ID:?}"
fi

sign() {
    if [ -n "${RUBBAN_SIGN_KEYCHAIN:-}" ]; then
        codesign --force --options runtime --timestamp --keychain "$RUBBAN_SIGN_KEYCHAIN" \
            --sign "$RUBBAN_SIGN_ID" "$1"
    else
        codesign --force --options runtime --timestamp --sign "$RUBBAN_SIGN_ID" "$1"
    fi
}

main="$app/Contents/MacOS/$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$app/Contents/Info.plist")"
count=0
find "$app/Contents" -type f \( -perm -u+x -o -name '*.dylib' -o -name '*.so' \) > "${TMPDIR:-/tmp}/rubban-sign.$$"
while IFS= read -r file; do
    [ "$file" = "$main" ] && continue  # signed with the bundle, last
    case "$(file -b "$file")" in
        Mach-O*) sign "$file" 2>/dev/null || { sign "$file"; exit 1; }; count=$((count + 1)) ;;
    esac
done < "${TMPDIR:-/tmp}/rubban-sign.$$"
rm -f "${TMPDIR:-/tmp}/rubban-sign.$$"
sign "$app"
codesign --verify --deep --strict "$app"
echo "signed $count programs and libraries, and the app"

pack() {
    rm -f "$zip"
    ditto -c -k --sequesterRsrc --keepParent "$app" "$zip"
}
pack
result=$(xcrun notarytool submit "$zip" --wait --timeout "${RUBBAN_NOTARY_TIMEOUT:-20m}" \
    --output-format json "$@") || { echo "$result" >&2; exit 1; }
id=$(printf '%s' "$result" | sed -n 's/.*"id" *: *"\([^"]*\)".*/\1/p')
case "$result" in
    *'"status":"Accepted"'* | *'"status": "Accepted"'*) ;;
    *)
        echo "Apple did not accept the app:" >&2
        [ -z "$id" ] || xcrun notarytool log "$id" "$@" >&2 || true
        exit 1
        ;;
esac
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute "$app"
pack
echo "$zip"
