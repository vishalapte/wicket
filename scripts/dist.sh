#!/bin/sh
# Build dist/wicket-<os>-<arch>.tar.gz and its .sha256, one pair per platform named, from HEAD.
#
# Usage: sh scripts/dist.sh [<os>-<arch> ...]     (`make dist`, `make dist PLATFORMS="..."`)
#   <os>-<arch> is darwin-arm64, darwin-amd64, linux-arm64 or linux-amd64; with none, the
#   platform this runs on.
#
# Each tarball is one folder, wicket/: python-build-standalone's relocatable CPython for that
# platform, with wicket and its `admin` extra installed in it, and bin/wicket, which runs that
# Python wherever the folder is unpacked (AWS CLI v2's shape). install.sh and the Homebrew
# formula both install it, so the thing tested is the thing shipped.
#
# It builds the commit at HEAD (`git archive`), never uncommitted work. The packages are installed
# by this machine's own python-build-standalone CPython with pip's --platform, which takes only
# built wheels, so any platform builds on any machine: wicket's wheel is pure Python, and Jinja
# and MarkupSafe publish wheels for every platform here. It needs git, curl, tar and network
# access (python-build-standalone from GitHub, wheels from PyPI).
set -eu

# python-build-standalone release, its CPython, and each build's SHA-256 (GitHub's digest).
PBS_RELEASE=20261215
PBS_PYTHON=3.14.11
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}"
SUPPORTED="darwin-arm64 darwin-amd64 linux-arm64 linux-amd64"

die() { printf 'dist: %s\n' "$1" >&2; exit 1; }

sha256() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

# platform_facts <os>-<arch>: sets TRIPLE, PBS_SHA and WHEEL_PLATFORM for that platform.
platform_facts() {
    case "$1" in
        darwin-arm64)
            TRIPLE=aarch64-apple-darwin WHEEL_PLATFORM=macosx_11_0_arm64
            PBS_SHA=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c ;;
        darwin-amd64)
            TRIPLE=x86_64-apple-darwin WHEEL_PLATFORM=macosx_10_13_x86_64
            PBS_SHA=9e108fdb39f20ebcd1e618c3ece8d34e9b98731429e5f81729c867e94604b191 ;;
        linux-arm64)
            TRIPLE=aarch64-unknown-linux-gnu WHEEL_PLATFORM=manylinux_2_17_aarch64
            PBS_SHA=0d5e1d3b73331d78d11d2d8653f20fb6efb1ac2fac62845cd7fdd87dc2da2758 ;;
        linux-amd64)
            TRIPLE=x86_64-unknown-linux-gnu WHEEL_PLATFORM=manylinux_2_17_x86_64
            PBS_SHA=af8720bd1e0d71d84f3da6cbf0d8ac93fc1bc381e868f173c880a3f134bd0b19 ;;
        *) die "no build for '$1'; the platforms are: $SUPPORTED" ;;
    esac
}

host_platform() {
    case "$(uname -s)" in Darwin) os=darwin ;; Linux) os=linux ;; *) os="$(uname -s)" ;; esac
    case "$(uname -m)" in arm64 | aarch64) arch=arm64 ;; x86_64 | amd64) arch=amd64 ;; *) arch="$(uname -m)" ;; esac
    printf '%s-%s\n' "$os" "$arch"
}

# fetch_python <os>-<arch> <into>: unpack that platform's CPython as <into>/python/.
fetch_python() {
    platform_facts "$1"
    file="cpython-${PBS_PYTHON}+${PBS_RELEASE}-${TRIPLE}-install_only_stripped.tar.gz"
    [ -f "$WORK/$file" ] || curl -fsSL -o "$WORK/$file" "$PBS_URL/$file" || die "could not download $PBS_URL/$file"
    [ "$(sha256 "$WORK/$file")" = "$PBS_SHA" ] || die "$file does not match its pinned SHA-256"
    mkdir -p "$2"
    tar -xzf "$WORK/$file" -C "$2"
}

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ "$#" -gt 0 ] || set -- "$(host_platform)"
for platform in "$@"; do platform_facts "$platform"; done

# macOS's tar (bsdtar) records each file's extended attributes as pax headers that GNU tar
# warns about on every file; a build carries none.
NO_XATTRS=""
case "$(tar --version 2>/dev/null)" in *bsdtar*) NO_XATTRS="--no-xattrs --no-mac-metadata" ;; esac

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_REQUIRE_VIRTUALENV=0 PYTHONNOUSERSITE=1

# The build tool: this machine's CPython, the same minor version as every payload, so the
# bytecode pip compiles is the payload's own.
fetch_python "$(host_platform)" "$WORK/tool"
TOOL="$WORK/tool/python/bin/python3"

mkdir "$WORK/src" "$WORK/wheel"
git -C "$ROOT" archive HEAD | tar -x -C "$WORK/src"
"$TOOL" -m pip wheel -q --no-deps -w "$WORK/wheel" "$WORK/src"
WHEEL="$(ls "$WORK/wheel"/wicket-*.whl)"
mkdir -p "$ROOT/dist"

for platform in "$@"; do
    platform_facts "$platform"
    stage="$WORK/stage-$platform"
    fetch_python "$platform" "$stage"
    mv "$stage/python" "$stage/wicket"
    tree="$stage/wicket"
    site="$(cd "$tree/lib" && ls -d python3.*)/site-packages"
    # --target holds the packages, their data-files (share/) and pip's scripts (bin/, which name
    # the build tool's path, so they are dropped for bin/wicket below).
    "$TOOL" -m pip install -q --target "$stage/target" --platform "$WHEEL_PLATFORM" \
        --python-version "${PBS_PYTHON%.*}" --implementation cp --only-binary=:all: \
        "${WHEEL}[admin]"
    mkdir -p "$tree/share"
    mv "$stage/target/share/wicket" "$tree/share/wicket"
    rm -rf "$stage/target/bin" "$stage/target/share"
    for item in "$stage/target"/* "$stage/target"/.[!.]*; do
        [ -e "$item" ] && mv "$item" "$tree/lib/$site/"
    done
    cat >"$tree/bin/wicket" <<'EOF'
#!/bin/sh
# wicket's command: run the Python in this folder, wherever it was unpacked, through any links.
self="$0"
while [ -L "$self" ]; do
    link="$(readlink "$self")"
    case "$link" in /*) self="$link" ;; *) self="$(dirname "$self")/$link" ;; esac
done
exec "$(cd "$(dirname "$self")" && pwd -P)/python3" -m wicket "$@"
EOF
    chmod 755 "$tree/bin/wicket"
    name="wicket-${platform}.tar.gz"
    COPYFILE_DISABLE=1 tar -czf "$ROOT/dist/$name" $NO_XATTRS -C "$stage" wicket
    (cd "$ROOT/dist" && printf '%s  %s\n' "$(sha256 "$name")" "$name" >"$name.sha256")
    printf 'dist: %s\n' "$(cat "$ROOT/dist/$name.sha256")"
done
