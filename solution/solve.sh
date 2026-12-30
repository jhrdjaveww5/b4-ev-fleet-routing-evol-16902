#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="${1:-$(cd "$SCRIPT_DIR/.." && pwd)}"
if [ "${ALT:-0}" = "1" ]; then
  PATCH_FILE="$SCRIPT_DIR/alt_impl.patch"
  MARKER="whole-percent SoC bucket"
  LABEL="alternative solution"
else
  PATCH_FILE="$SCRIPT_DIR/reference.patch"
  MARKER="Pareto labels"
  LABEL="reference solution"
fi
if grep -q "$MARKER" "$TARGET/environment/app/ev_router.py" 2>/dev/null; then
  echo "$LABEL already applied"
  exit 0
fi
python3 "$SCRIPT_DIR/apply_patch.py" "$PATCH_FILE" "$TARGET"
echo "$LABEL applied"
