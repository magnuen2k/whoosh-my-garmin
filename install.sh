#!/bin/bash
# macOS bootstrap. Keep execution at the end so an incomplete download cannot start installation.
set -euo pipefail

install_whooshmygarmin() {
    if [[ $# == 0 ]]; then set -- magnuen2k/whoosh-my-garmin; fi
    [[ $# == 1 && "$1" =~ ^[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+$ ]] || {
        echo "Usage: bash install.sh GITHUB-OWNER/REPOSITORY" >&2; return 2;
    }
    local repo="https://github.com/$1.git"
    local base="${WHOOSHMYGARMIN_BOOTSTRAP_DIR:-$HOME/Library/Application Support/WhooshMyGarmin Installer}"
    local source="$base/source"
    local installer
    [[ "$(uname -s)" == Darwin ]] || { echo "WhooshMyGarmin requires macOS." >&2; return 1; }
    if ! xcrun --find swiftc >/dev/null 2>&1; then
        xcode-select --install || true
        echo "Finish installing Apple Command Line Tools, then run this installer again." >&2
        return 1
    fi
    mkdir -p "$base"
    if [[ -e "$source" ]]; then
        [[ -d "$source/.git" && "$(git -C "$source" config --get remote.origin.url)" == "$repo" ]] || {
            echo "The installer source directory already belongs to another checkout: $source" >&2; return 1;
        }
        [[ -z "$(git -C "$source" status --porcelain)" ]] || {
            echo "The installer checkout contains local edits: $source" >&2; return 1;
        }
        git -C "$source" pull --ff-only
    else
        git clone -- "$repo" "$source"
    fi

    export PATH="$base/tools:$HOME/.local/bin:$PATH"
    if ! command -v uv >/dev/null; then
        installer="$(mktemp -t whooshmygarmin-uv)"
        if ! curl --proto '=https' -fsSL https://astral.sh/uv/install.sh -o "$installer" ||
           ! UV_UNMANAGED_INSTALL="$base/tools" sh "$installer"; then
            rm -f "$installer"
            echo "Could not install uv. Run the bootstrap again to retry." >&2
            return 1
        fi
        rm -f "$installer"
    fi
    "$source/scripts/whooshmygarmin" install
    echo "Launch WhooshMyGarmin with: open \"\${HOME}/Applications/WhooshMyGarmin.app\""
}

install_whooshmygarmin "$@"
