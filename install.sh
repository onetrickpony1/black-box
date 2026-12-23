#!/bin/sh
# black-box installer for macOS and Linux. No admin rights needed.
#
#   curl -LsSf https://raw.githubusercontent.com/onetrickpony1/black-box/main/install.sh | sh
#
# What it does:
#   1. installs uv (https://docs.astral.sh/uv/) if missing: it manages Python for black-box
#   2. installs the newest black-box in its own isolated environment, with its own Python if needed
#   3. puts the black-box command on your PATH
# Run it again to update. Uninstall: uv tool uninstall black-box
#
# Everything is inside main(), which runs on the last line: if the download is cut off
# part way, nothing runs at all.

main() {
    set -eu
    SOURCE="${BLACK_BOX_SOURCE:-git+https://github.com/onetrickpony1/black-box}"
    PYTHON="${BLACK_BOX_PYTHON:-3.12}"

    command -v git >/dev/null 2>&1 || fail "needs git: it keeps the history of your data folder. Install it and run this again"

    find_uv
    if [ -z "${UV:-}" ]; then
        say "Installing uv (Python manager, from astral.sh)"
        if command -v curl >/dev/null 2>&1; then
            curl -LsSf https://astral.sh/uv/install.sh | sh
        elif command -v wget >/dev/null 2>&1; then
            wget -qO- https://astral.sh/uv/install.sh | sh
        else
            fail "needs curl or wget to download uv"
        fi
        find_uv
        [ -n "${UV:-}" ] || fail "uv was installed but can't be found; open a new terminal and run this again"
    fi

    say "Installing black-box from $SOURCE (Python $PYTHON is downloaded if needed)"
    "$UV" tool install --force --reinstall-package black-box --python "$PYTHON" "$SOURCE" \
        || fail "installing black-box failed (see above)"

    "$UV" tool update-shell >/dev/null 2>&1 || true
    BIN="$("$UV" tool dir --bin)"
    [ -x "$BIN/black-box" ] || fail "black-box was installed but $BIN/black-box is missing"
    "$BIN/black-box" --help >/dev/null || fail "black-box was installed but doesn't start"

    say "Done: black-box is in $BIN"
    case ":$PATH:" in
        *":$BIN:"*) ;;
        *) printf 'Open a NEW terminal so the command is found (it is in %s).\n' "$BIN" ;;
    esac
    command -v claude >/dev/null 2>&1 || printf '\nClaude Code (claude) was not found. Install it and sign in before using black-box.\n'
    command -v wrong-number >/dev/null 2>&1 || printf '\nwrong-number was not found. black-box talks to you through it: see the README.\n'
    printf '\nNext:   black-box init\nGuide:  https://github.com/onetrickpony1/black-box#quick-start\n'
}

say() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nblack-box installer: %s\n' "$*" >&2; exit 1; }

find_uv() {
    UV=""
    if command -v uv >/dev/null 2>&1; then
        UV="$(command -v uv)"
        return
    fi
    for c in "${UV_INSTALL_DIR:-}/uv" "${UV_INSTALL_DIR:-}/bin/uv" "${XDG_BIN_HOME:-$HOME/.local/bin}/uv" \
             "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$c" ]; then
            UV="$c"
            return
        fi
    done
}

main "$@"
