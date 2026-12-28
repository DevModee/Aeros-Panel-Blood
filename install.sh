#!/bin/sh
# Install the Linux binary matching the machine without root.
set -eu
umask 077
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64|Linux-amd64) arch=x64; digest=2d7146ba51d467ac31acc3cdfa96c8817ac80cbf307ba602ccd11608a705d82a ;;
    Linux-aarch64|Linux-arm64) arch=arm64; digest=511988c79ff9e28529c4c6f78b7080e11e1f4e18c6e9dce690e34dc7ef7c9915 ;;
    Linux-i386|Linux-i486|Linux-i586|Linux-i686)
        echo "Installing the x86 32-bit compatibility edition (Go)."
        arch=386; digest=2b19d65314fc5462bb93648b1ed236fadd74c055b8a9ab87ce5f072cc69d8b93 ;;
    *) echo "Requires Linux x86-64, ARM64 or x86 32-bit." >&2; exit 1 ;;
esac
[ "$(id -u)" != 0 ] || { echo "Run as your unprivileged panel user." >&2; exit 1; }
dir="${AEROS_BIN_DIR:-$HOME/.local/bin}"
case "$dir" in /*) ;; *) echo "Choose an absolute install directory." >&2; exit 1 ;; esac
mkdir -p "$dir"
tmp=$(mktemp -d "$dir/.aeros.XXXXXXXX")
trap 'rm -f "$tmp/candidate"; rmdir "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
url=https://github.com/DevModee/Aeros-Panel-Blood/releases/download/v0.5.0/aeros-linux-$arch
curl -q -fsSL --proto '=https' --proto-redir '=https' "$url" -o "$tmp/candidate"
echo "$digest  $tmp/candidate" | sha256sum -c -
chmod 700 "$tmp/candidate"
if [ -e "$dir/aeros" ] || [ -L "$dir/aeros" ]; then
    echo "Existing $dir/aeros left untouched. Choose another AEROS_BIN_DIR." >&2
    exit 1
fi
ln "$tmp/candidate" "$dir/aeros"
echo "Installed $dir/aeros"
echo "Run $dir/aeros for local read-only mode. For operator setup, see docs/operations.md."
