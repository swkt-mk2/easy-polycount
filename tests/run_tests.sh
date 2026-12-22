#!/usr/bin/env bash
# Build, validate, install into an isolated Blender profile, and run tests/smoke.py.
# The normal Blender user profile is never touched.
# Usage: bash tests/run_tests.sh [path/to/blender]
set -euo pipefail
BLENDER="${1:-blender}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/addon/blender_manifest.toml")"
DIST="$ROOT/dist"
ZIP="$DIST/easy_polycount-$VERSION.zip"
mkdir -p "$DIST"
rm -f "$ZIP"
"$BLENDER" --factory-startup --command extension build --source-dir "$ROOT/addon" --output-dir "$DIST"
"$BLENDER" --factory-startup --command extension validate "$ZIP"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/epc-test-XXXXXX")"
export BLENDER_USER_RESOURCES="$TMP/profile" EPC_TEST_OUTPUT="$TMP/out"
"$BLENDER" --factory-startup --command extension install-file -r user_default -e "$ZIP"
"$BLENDER" -b --factory-startup --python-exit-code 1 --python "$ROOT/tests/smoke.py"
echo "OK: $ZIP  (scratch: $TMP)"
