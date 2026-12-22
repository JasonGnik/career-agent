#!/bin/bash
set -euo pipefail

if [[ $# != 2 || $1 != *.app || ! -d "$1/Contents/MacOS" || -z $2 ]]; then
    echo 'Usage: sign-mac.sh "/path/to/Career Agent.app" <notarytool-keychain-profile|--sign-only|--adhoc>' >&2
    exit 2
fi

app=$(cd "$1" && pwd -P)
profile=$2
entitlements="$(cd "$(dirname "$0")" && pwd)/entitlements.plist"
identity=-
options=(--timestamp=none)
if [[ $profile != --adhoc ]]; then
    identity=$(security find-identity -v -p codesigning | awk -F'"' '/"Developer ID Application: / && !found {print $2; found=1}')
    if [[ -z $identity ]]; then
        echo 'Install a Developer ID Application certificate and private key in your keychain.' >&2
        exit 1
    fi
    options=(--options runtime --timestamp)
fi

# Sign Python extensions and nested frameworks before their containing bundles.
find "$app" -depth \( -type f \( -perm -100 -o -name '*.so' -o -name '*.dylib' -o -name '*.node' \) \
    -o -type d \( -name '*.app' -o -name '*.framework' -o -name '*.xpc' \) \) -print0 |
while IFS= read -r -d '' item; do
    if [[ -f $item && $(file -b "$item") != *Mach-O* ]]; then
        continue
    fi
    sign=(codesign --force --sign "$identity" "${options[@]}")
    case $item in
        *.app|*/bin/python3.12) sign+=(--entitlements "$entitlements") ;;
    esac
    "${sign[@]}" "$item"
done
codesign --verify --deep --strict --verbose=2 "$app"
[[ $profile != --adhoc && $profile != --sign-only ]] || exit 0

archive=$(mktemp -d)/CareerAgent.zip
trap 'unlink "$archive" 2>/dev/null || true; rmdir "$(dirname "$archive")"' EXIT
ditto -c -k --keepParent "$app" "$archive"
xcrun notarytool submit "$archive" --keychain-profile "$profile" --wait --timeout 40m
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose=2 "$app"
