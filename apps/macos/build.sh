#!/bin/bash
set -eu
cd "$(dirname "$0")"
root="$(cd ../.. && pwd)"
build_dir="${WHOOSHMYGARMIN_BUILD_DIR:-$PWD/build}"
app="$build_dir/WhooshMyGarmin.app"
core_bin="${WHOOSHMYGARMIN_CORE_BIN:-$root/core/.venv/bin/whooshmygarmin}"
test -x "$core_bin" || { echo 'Run uv sync --project core from the repository root first.' >&2; exit 1; }
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
printf '%s' "$core_bin" > "$app/Contents/Resources/core-path"
cp Info.plist "$app/Contents/Info.plist"
version=$("$core_bin" --version)
/usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string ${version#WhooshMyGarmin }" "$app/Contents/Info.plist"
xcrun swiftc -parse-as-library -target "$(uname -m)-apple-macos13.0" -module-cache-path "${WHOOSHMYGARMIN_MODULE_CACHE:-$PWD/build/modules}" Core.swift Theme.swift SyncHistory.swift Dashboard.swift ProfileImport.swift Activities.swift Panel.swift WhooshMyGarmin.swift -o "$app/Contents/MacOS/WhooshMyGarmin"
codesign --force --sign - "$app"
echo "$app"
