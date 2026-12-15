#!/usr/bin/env bash
# Fail-closed re-verification of scanned image archives downloaded with actions/download-artifact@v4 `pattern:`.
# Layout: <root>/team-0-image-<component>/{<component>.tar,<component>.tar.sha256,...}. The build-scan job wrote the
# checksum as `<sha256>  image-evidence/<component>.tar` (path relative to the build workspace), so it cannot be run
# in place; this script requires that exact line shape and then verifies the archive by basename in its own folder.
# Usage: verify_image_archives.sh <root> <component>...   (the exact expected set; missing/extra/mismatch fails)
set -Eeuo pipefail
root="${1:?usage: verify_image_archives.sh <root> <component>...}"; shift
(($# >= 1)) || { echo "no expected components" >&2; exit 2; }
[[ -d "$root" ]] || { echo "missing archive root $root" >&2; exit 1; }
expected=$(printf 'team-0-image-%s\n' "$@" | LC_ALL=C sort)
actual=$(cd "$root" && ls -A | LC_ALL=C sort)
[[ "$actual" == "$expected" ]] || { echo "archive set mismatch" >&2; echo "expected:" >&2; echo "$expected" >&2; echo "actual:" >&2; echo "$actual" >&2; exit 1; }
count=0
for c in "$@"; do
  [[ "$c" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "invalid component $c" >&2; exit 2; }
  dir="$root/team-0-image-$c"
  [[ -d "$dir" && ! -L "$dir" ]] || { echo "missing folder for $c" >&2; exit 1; }
  [[ -f "$dir/$c.tar" && ! -L "$dir/$c.tar" && -f "$dir/$c.tar.sha256" && ! -L "$dir/$c.tar.sha256" ]] \
    || { echo "missing archive or checksum for $c" >&2; exit 1; }
  [[ "$(find "$dir" -maxdepth 1 -name '*.tar' | wc -l | tr -d ' ')" == 1 ]] || { echo "unexpected extra archive in $c" >&2; exit 1; }
  [[ "$(wc -l < "$dir/$c.tar.sha256" | tr -d ' ')" == 1 ]] || { echo "checksum for $c must be one line" >&2; exit 1; }
  line=$(cat "$dir/$c.tar.sha256")
  [[ "$line" =~ ^([0-9a-f]{64})\ \ (image-evidence/)?"$c".tar$ ]] || { echo "unexpected checksum line for $c" >&2; exit 1; }
  hash="${BASH_REMATCH[1]}"
  (cd "$dir" && printf '%s  %s\n' "$hash" "$c.tar" | { if command -v sha256sum >/dev/null; then sha256sum -c -; else shasum -a 256 -c -; fi; })
  count=$((count + 1))
done
test "$count" -eq "$#"
echo "verified ${count} scanned image archives"
