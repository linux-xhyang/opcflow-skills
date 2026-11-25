#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
target="${1:-}"
build_args=(build --release --locked --manifest-path "$root/Cargo.toml")
if [ -n "$target" ]; then build_args+=(--target "$target"); fi
"${CARGO:-cargo}" "${build_args[@]}"
if [ -n "$target" ]; then
  binary="$root/target/$target/release/herdr-sessions"
  platform="$target"
else
  binary="$root/target/release/herdr-sessions"
  platform="$(uname -s | tr '[:upper:]' '[:lower:]')-$(uname -m)"
fi
destination="$root/../bin/$platform"
mkdir -p "$destination"
cp "$binary" "$destination/herdr-sessions"
cp "$root/../HOPBACK-LICENSE" "$destination/HOPBACK-LICENSE"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$destination" && sha256sum herdr-sessions > SHA256SUMS)
else
  (cd "$destination" && shasum -a 256 herdr-sessions > SHA256SUMS)
fi
printf 'Built: %s\n' "$destination/herdr-sessions"
