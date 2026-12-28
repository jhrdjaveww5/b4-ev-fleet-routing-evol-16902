#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "${1:-local}" = "docker" ]; then
  docker compose build
  docker compose run --rm app python -m environment.app.seed_roadgraph
  bash audit/verify_all.sh local
else
  python3 audit/verify_all.py
fi
