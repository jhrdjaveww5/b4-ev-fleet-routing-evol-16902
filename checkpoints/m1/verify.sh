#!/bin/sh
# M1 ICE baseline checkpoint verification.
set -u
export PYTHONDONTWRITEBYTECODE=1
unset REQUIRE_LIVE_INFRA PGHOST REDIS_HOST API_BASE_URL
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT INT TERM
WORK="$TMP/repo"
mkdir -p "$WORK"
cp -a "$ROOT/." "$WORK/"
rm -rf "$WORK/.git" "$WORK/.pytest_cache" "$WORK/.ruff_cache"
find "$WORK" -name __pycache__ -type d -prune -exec rm -rf {} +
cd "$WORK" || exit 1
python3 -B -m unittest discover -s tests -p test_outputs.py -k "test_v1_manifest_byte_identical" -v > "$TMP/out1.log" 2>&1
CODE=$?
tail -n 20 "$TMP/out1.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
python3 -B -m unittest discover -s tests -p test_outputs.py -k "test_seeded_graph_shape_and_hash" -v > "$TMP/out2.log" 2>&1
CODE=$?
tail -n 20 "$TMP/out2.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
echo "m1 checkpoint replay passed"
