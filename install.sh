#!/bin/sh
# Install the x86-64 Linux binary without root. The workspace is created by Blood.
set -eu
umask 077
[ "$(uname -s)-$(uname -m)" = Linux-x86_64 ] || { echo "Requires Linux x86-64." >&2; exit 1; }
[ "$(id -u)" != 0 ] || { echo "Run as your unprivileged panel user." >&2; exit 1; }
dir="${AEROS_BIN_DIR:-$HOME/.local/bin}"
case "$dir" in /*) ;; *) echo "Choose an absolute install directory." >&2; exit 1 ;; esac
mkdir -p "$dir"
tmp=$(mktemp -d "$dir/.aeros.XXXXXXXX")
trap 'rm -f "$tmp/aeros-linux-x64"; rmdir "$tmp"' EXIT
trap 'exit 1' INT TERM HUP
url=https://github.com/DevModee/Aeros-Panel-Blood/releases/download/v0.4.1/aeros-linux-x64
curl -q -fsSL --proto '=https' --proto-redir '=https' "$url" -o "$tmp/aeros-linux-x64"
echo "66e4ac12063d3656d56cdc044a6dc6ef529dbb8a73c36bf85c321c57b8d6ce73  $tmp/aeros-linux-x64" | sha256sum -c -
chmod 700 "$tmp/aeros-linux-x64"
if [ -e "$dir/aeros" ] || [ -L "$dir/aeros" ]; then
    echo "Existing $dir/aeros left untouched. Choose another AEROS_BIN_DIR." >&2
    exit 1
fi
ln "$tmp/aeros-linux-x64" "$dir/aeros"
echo "Installed $dir/aeros"
echo "Run $dir/aeros for local read-only mode. For operator setup, see docs/operations.md."
