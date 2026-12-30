#!/usr/bin/env bash
# Offline verification for b4-ev-fleet-routing-evol-16902 version 3.0.0.
# Default run writes logs to a temporary directory and leaves the tree
# clean. Set VERIFY_OUT=audit to refresh the recorded audit artifacts,
# then regenerate audit/SHA256SUMS. Live PostgreSQL, Redis and HTTP
# checks run through docker compose run --rm verify.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONDONTWRITEBYTECODE=1
unset REQUIRE_LIVE_INFRA PGHOST REDIS_HOST API_BASE_URL
if [ -n "${VERIFY_OUT:-}" ]; then
  python3 -B audit/verify_all.py --out-dir "${VERIFY_OUT}"
else
  python3 -B audit/verify_all.py
fi
