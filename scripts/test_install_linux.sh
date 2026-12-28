#!/bin/sh
# Test install.sh on Linux, arm64 and amd64, from this Mac: `make test-install-linux`.
#
# It starts a throwaway Ubuntu VM in Lima (vz, with Rosetta, so an x86_64 Python runs too),
# serves dist/ inside it, and runs install.sh twice into a fresh $HOME each time: once as the VM
# is (linux-arm64), once with `uname -m` answering x86_64 (linux-amd64, run through Rosetta).
# Each run must link ~/.local/bin/wicket, and `wicket --version` and `wicket mailjobs --help`
# must run from the installed tree. Ubuntu's amd64 C library is installed in the VM for
# Rosetta. The VM is deleted at the end, pass or fail. Only dist/ is
# mounted, read-only; nothing else of this machine is visible in the VM.
#
# It needs limactl (`make install-dev` installs Lima on macOS) and dist/wicket-linux-arm64.tar.gz
# and dist/wicket-linux-amd64.tar.gz with their .sha256 (`make dist PLATFORMS="linux-arm64
# linux-amd64"`). On Linux, run install.sh natively instead.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VM="wicket-install-test-$$"
DIST="$ROOT/dist"

command -v limactl >/dev/null 2>&1 || { echo "test-install-linux: limactl not found; run make install-dev" >&2; exit 2; }
for p in linux-arm64 linux-amd64; do
    [ -f "$DIST/wicket-$p.tar.gz" ] && [ -f "$DIST/wicket-$p.tar.gz.sha256" ] \
        || { echo "test-install-linux: dist/wicket-$p.tar.gz or its .sha256 is missing; run make dist PLATFORMS=\"linux-arm64 linux-amd64\"" >&2; exit 2; }
done

trap 'limactl delete --force "$VM" >/dev/null 2>&1 || true' EXIT
limactl start --tty=false --name="$VM" --vm-type=vz --rosetta --containerd=none \
    --mount-only="$DIST" template:ubuntu-24.04
limactl copy "$ROOT/install.sh" "$VM:/tmp/install.sh"

limactl shell "$VM" sh -eu -s "$DIST" <<'EOF'
dist="$1"
# Rosetta runs x86_64 binaries but brings no x86_64 C library; Ubuntu's amd64 libc6 is the one
# the linux-amd64 build's Python loads.
sudo dpkg --add-architecture amd64 </dev/null
sudo sed -i 's/^Types: deb$/Types: deb\nArchitectures: arm64/' /etc/apt/sources.list.d/ubuntu.sources
printf 'Types: deb\nURIs: http://archive.ubuntu.com/ubuntu/\nSuites: noble noble-updates noble-security\nComponents: main\nArchitectures: amd64\n' \
    | sudo tee /etc/apt/sources.list.d/amd64.sources >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq </dev/null && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq libc6:amd64 </dev/null >/dev/null
python3 -m http.server --bind 127.0.0.1 --directory "$dist" 8731 >/dev/null 2>&1 &
server=$!
trap 'kill $server' EXIT
sleep 1
fake="$(mktemp -d)"
printf '#!/bin/sh\nif [ "${1:-}" = -m ]; then echo x86_64; else exec /usr/bin/uname "$@"; fi\n' >"$fake/uname"
chmod 755 "$fake/uname"
for arch in arm64 amd64; do
    home="$(mktemp -d)"
    path="$PATH"
    [ "$arch" = amd64 ] && path="$fake:$PATH"
    echo "== linux-$arch"
    env HOME="$home" PATH="$path" SHELL=/bin/bash WICKET_DOWNLOAD_BASE=http://127.0.0.1:8731 sh /tmp/install.sh
    "$home/.local/lib/wicket/bin/python3" -c 'import platform; print("python runs as", platform.machine())'
    "$home/.local/bin/wicket" --version
    "$home/.local/bin/wicket" mailjobs --help >/dev/null
    echo "wicket mailjobs --help: exit 0"
    grep -c "$home/.local/bin" "$home/.bashrc" "$home/.bash_profile" 2>/dev/null || true
done
EOF
echo "test-install-linux: pass"
