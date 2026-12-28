#!/bin/sh
# wicket installer: the release's build for this OS and architecture, from GitHub Releases.
#
#   curl -fsSL https://wicket.xcv.org/install.sh | sh
#   curl -fsSL https://wicket.xcv.org/install.sh | sh -s -- --no-init --no-modify-path
#
# It unpacks the build into ~/.local/lib/wicket and links ~/.local/bin/wicket; it never uses
# sudo. Run again, it replaces the build in place: an upgrade. README.md, "Install", says the rest.
#
# Environment:
#   WICKET_VERSION         a release, as v0.30.0 or 0.30.0 (default: the latest release)
#   WICKET_DOWNLOAD_BASE   the URL of a folder holding wicket-<os>-<arch>.tar.gz and its .sha256,
#                          read in place of the GitHub release (WICKET_VERSION is then unused);
#                          a test serves `make dist`'s dist/ folder here
#   NO_COLOR               no colour
set -eu

REPO="vishalapte/wicket"

BOLD="" GREEN="" RED="" RESET=""
if [ -z "${NO_COLOR:-}" ] && [ -t 1 ]; then
    BOLD="$(printf '\033[1m')" GREEN="$(printf '\033[32m')" RED="$(printf '\033[31m')" RESET="$(printf '\033[0m')"
fi
info() { printf '%sinfo%s  %s\n' "$GREEN" "$RESET" "$1"; }
die() { printf '%serror%s %s\n' "$RED" "$RESET" "$1" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "$1 is required but not found; install it first"; }

MODIFY_PATH=1
INIT=1
while [ "$#" -gt 0 ]; do
    case "$1" in
        --help | -h)
            cat <<'EOF'
wicket installer: the release's build for this OS and architecture, from GitHub Releases.
It unpacks it into ~/.local/lib/wicket and links ~/.local/bin/wicket; run again, it upgrades.

Usage:
  curl -fsSL https://wicket.xcv.org/install.sh | sh
  curl -fsSL https://wicket.xcv.org/install.sh | sh -s -- [options]

Options:
  --no-modify-path   do not add ~/.local/bin to PATH in your shell's rc file
  --no-init          do not set an account up with `wicket init` after installing

Environment:
  WICKET_VERSION         a release, as v0.30.0 or 0.30.0 (default: the latest)
  WICKET_DOWNLOAD_BASE   a folder URL holding the tarball and its .sha256, in place of GitHub
  NO_COLOR               no colour
EOF
            exit 0 ;;
        --no-modify-path) MODIFY_PATH=0 ;;
        --no-init) INIT=0 ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
done

[ -n "${HOME:-}" ] || die "HOME is not set, so there is no ~/.local to install into"
need curl
need tar

case "$(uname -s)" in
    Darwin) OS=darwin ;;
    Linux) OS=linux ;;
    *) die "wicket has no build for $(uname -s); it is built for Darwin (macOS) and Linux" ;;
esac
case "$(uname -m)" in
    arm64 | aarch64) ARCH=arm64 ;;
    x86_64 | amd64) ARCH=amd64 ;;
    *) die "wicket has no build for $(uname -m); it is built for arm64 (aarch64) and amd64 (x86_64)" ;;
esac

BIN_DIR="$HOME/.local/bin"
LIB_DIR="$HOME/.local/lib/wicket"
TARBALL="wicket-${OS}-${ARCH}.tar.gz"
VERSION="${WICKET_VERSION:-latest}"
if [ -n "${WICKET_DOWNLOAD_BASE:-}" ]; then
    BASE="${WICKET_DOWNLOAD_BASE%/}"
    RELEASE="$BASE"
elif [ "$VERSION" = latest ]; then
    BASE="https://github.com/${REPO}/releases/latest/download"
    RELEASE="https://api.github.com/repos/${REPO}/releases/latest"
else
    BASE="https://github.com/${REPO}/releases/download/v${VERSION#v}"
    RELEASE="https://api.github.com/repos/${REPO}/releases/tags/v${VERSION#v}"
fi

# A ~/.local/bin/wicket that is not this installer's link is someone else's command: kept.
if [ -e "$BIN_DIR/wicket" ] || [ -L "$BIN_DIR/wicket" ]; then
    [ "$(readlink "$BIN_DIR/wicket" 2>/dev/null || true)" = "$LIB_DIR/bin/wicket" ] \
        || die "$BIN_DIR/wicket is another command, not this installer's link; remove it, then run this again"
fi

# The builds a GitHub release holds, as <os>-<arch> words, read from its asset names.
builds_in_release() {
    curl -fsSL "$RELEASE" 2>/dev/null \
        | grep -o '"name": *"wicket-[a-z]*-[a-z0-9]*\.tar\.gz"' \
        | sed 's/.*"wicket-\(.*\)\.tar\.gz"/\1/' | tr '\n' ' '
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

info "Downloading $TARBALL from $BASE"
if ! curl -fsSL "$BASE/$TARBALL" -o "$TMP/$TARBALL"; then
    if [ -n "${WICKET_DOWNLOAD_BASE:-}" ]; then
        die "could not download $BASE/$TARBALL"
    fi
    builds="$(builds_in_release)"
    die "this release has no build for ${OS}-${ARCH} (builds: ${builds:-none found at $RELEASE})"
fi
curl -fsSL "$BASE/$TARBALL.sha256" -o "$TMP/$TARBALL.sha256" \
    || die "could not download $BASE/$TARBALL.sha256, so the build cannot be checked"

if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$TMP/$TARBALL" | cut -d' ' -f1)"
else
    need shasum
    actual="$(shasum -a 256 "$TMP/$TARBALL" | cut -d' ' -f1)"
fi
expected="$(cut -d' ' -f1 <"$TMP/$TARBALL.sha256")"
[ "$actual" = "$expected" ] || die "$TARBALL does not match its .sha256 ($actual, not $expected); nothing was installed"
info "Checksum verified"

# Unpack beside the old build, then swap, so a failed unpack leaves the old build working.
mkdir -p "$HOME/.local/lib" "$BIN_DIR"
NEW="$LIB_DIR.new.$$"
rm -rf "$NEW"
mkdir "$NEW"
tar -xzf "$TMP/$TARBALL" -C "$NEW" --strip-components=1 || { rm -rf "$NEW"; die "could not unpack $TARBALL"; }
installed="$("$NEW/bin/wicket" --version)" || { rm -rf "$NEW"; die "$TARBALL does not run on this machine; nothing was installed"; }
rm -rf "$LIB_DIR"
mv "$NEW" "$LIB_DIR"
ln -sf "$LIB_DIR/bin/wicket" "$BIN_DIR/wicket"
info "Installed $installed in $LIB_DIR, linked from $BIN_DIR/wicket"

PATH_LINE="export PATH=\"$BIN_DIR:\$PATH\""
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        if [ "$MODIFY_PATH" -eq 1 ]; then
            case "$(basename "${SHELL:-/bin/sh}")" in
                zsh) RC="$HOME/.zshrc" ;;
                bash) if [ -f "$HOME/.bashrc" ]; then RC="$HOME/.bashrc"; else RC="$HOME/.bash_profile"; fi ;;
                fish) RC="$HOME/.config/fish/config.fish" PATH_LINE="fish_add_path -- '$BIN_DIR'" ;;
                *) RC="$HOME/.profile" ;;
            esac
            if [ -f "$RC" ] && grep -qF "$BIN_DIR" "$RC"; then
                info "$RC already adds $BIN_DIR to PATH; open a new shell to use it"
            else
                mkdir -p "$(dirname "$RC")"
                printf '\n# Added by the wicket installer\n%s\n' "$PATH_LINE" >>"$RC"
                info "Added $BIN_DIR to PATH in $RC; open a new shell to use it"
            fi
        else
            info "Add $BIN_DIR to your PATH: $PATH_LINE"
        fi ;;
esac

if [ "$INIT" -eq 0 ]; then
    exit 0
fi
# `wicket init` needs the account's address and provider, and asks for its app password, so it
# runs only where there is a terminal to ask on; `curl ... | sh` reads the script on stdin, so
# its questions are asked on /dev/tty.
PROVIDERS="$("$LIB_DIR/bin/python3" -c 'from wicket.provider import PROVIDERS; print("|".join(p.name for p in PROVIDERS))')"
INIT_LINE="wicket init <your address> --provider <${PROVIDERS}> --apply"
if [ -t 1 ] && (: </dev/tty) 2>/dev/null; then
    printf '\n%sSet an account up now.%s Its address (empty to skip): ' "$BOLD" "$RESET" >/dev/tty
    read -r ACCOUNT </dev/tty || ACCOUNT=""
    if [ -n "$ACCOUNT" ]; then
        printf 'Its provider (%s): ' "$PROVIDERS" >/dev/tty
        read -r PROVIDER </dev/tty || PROVIDER=""
        code=0
        "$BIN_DIR/wicket" init "$ACCOUNT" --provider "$PROVIDER" --apply </dev/tty || code=$?
        [ "$code" -eq 0 ] || die "wicket is installed, but wicket init exited $code; run it again: wicket init $ACCOUNT --provider <${PROVIDERS}> --apply"
        exit 0
    fi
fi
printf '\n%sSet an account up:%s\n    %s\n\n' "$BOLD" "$RESET" "$INIT_LINE"
