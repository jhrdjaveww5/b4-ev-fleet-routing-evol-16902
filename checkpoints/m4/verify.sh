#!/bin/sh
# M4 bay locking and V2 dispatch checkpoint verification.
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
python3 -B "$WORK/solution/apply_patch.py" "$WORK/checkpoints/m4/m4.patch" "$WORK" > "$TMP/apply.log" 2>&1
CODE=$?
tail -n 20 "$TMP/apply.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
cd "$WORK" || exit 1
python3 -B -m unittest discover -s tests -p "test_outputs.py" -v > "$TMP/out1.log" 2>&1
CODE=$?
tail -n 20 "$TMP/out1.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
python3 -B -m unittest discover -s tests -p "test_platform.py" -v > "$TMP/out2.log" 2>&1
CODE=$?
tail -n 20 "$TMP/out2.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
python3 -B -m unittest discover -s tests -p "test_infrastructure.py" -v > "$TMP/out3.log" 2>&1
CODE=$?
tail -n 20 "$TMP/out3.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
SCAN_DIR="$TMP/scan"
mkdir -p "$SCAN_DIR"
python3 -B audit/compliance_scan.py --out-dir "$SCAN_DIR" > "$TMP/scan.log" 2>&1
CODE=$?
tail -n 20 "$TMP/scan.log"
if [ "$CODE" -ne 0 ]; then
  exit 1
fi
echo "m4 checkpoint replay passed"
