#!/usr/bin/env bash
# Explicit helper-only installation; no Workflow deployment or layout switch.
set -euo pipefail
if [ "$#" -ne 1 ] && [ "$#" -ne 3 ]; then
  printf 'Usage: %s BINARY [--on HERDR_MACHINE]\n' "$0" >&2; exit 2
fi
binary="$1"
[ -f "$binary" ] || { printf 'Binary not found: %s\n' "$binary" >&2; exit 2; }
machine=""
if [ "$#" -eq 3 ]; then
  [ "$2" = --on ] || exit 2
  machine="$3"
  [ -n "$machine" ] || exit 2
fi
if command -v sha256sum >/dev/null 2>&1; then
  digest="$(sha256sum "$binary" | cut -d ' ' -f 1)"
else
  digest="$(shasum -a 256 "$binary" | cut -d ' ' -f 1)"
fi
install_source='set -eu
umask 077
directory="$HOME/.local/bin"
mkdir -p "$directory"
stage="$(mktemp "$directory/.herdr-sessions.XXXXXX")"
trap '\''rm -f "$stage"'\'' EXIT HUP INT TERM
cat > "$stage"
if command -v sha256sum >/dev/null 2>&1; then actual="$(sha256sum "$stage" | cut -d " " -f 1)"; else actual="$(shasum -a 256 "$stage" | cut -d " " -f 1)"; fi
[ "$actual" = "$1" ] || { echo "SHA256 mismatch" >&2; exit 1; }
chmod 755 "$stage"
"$stage" --request '\''{"op":"probe"}'\''
target="$directory/herdr-sessions"
if [ -e "$target" ] || [ -L "$target" ]; then
  [ -f "$target" ] && [ ! -L "$target" ] || { echo "Refuse non-regular installation target" >&2; exit 1; }
  "$target" --request '\''{"op":"probe"}'\'' >/dev/null
  [ ! -L "$target.previous" ] || { echo "Refuse symlink backup target" >&2; exit 1; }
  cp -p "$target" "$target.previous"
fi
mv -f "$stage" "$target"
trap - EXIT HUP INT TERM
printf "Installed: %s\n" "$target"'
if [ -n "$machine" ]; then
  hc exec --on "$machine" --timeout 60 -i sh -c "$install_source" sessions-install "$digest" < "$binary"
else
  sh -c "$install_source" sessions-install "$digest" < "$binary"
fi
