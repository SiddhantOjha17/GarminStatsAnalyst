#!/usr/bin/env bash
# Build a clean zip you can hand to someone else: your code and the built web interface, but NONE of your data,
# keys, login tokens, databases or caches.      Usage: scripts/package.sh [output.zip]     (NO_BUILD=1 skips the frontend build)
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -z "${NO_BUILD:-}" ]; then
  (cd frontend && pnpm install --silent && pnpm build)
fi
[ -f frontend/dist/index.html ] || { echo "frontend/dist is missing; build the frontend first"; exit 1; }

OUT="${1:-share/garmin-insights.zip}"
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"
zip -qr "$OUT" . \
  -x ".env" ".env.local" "data/*" ".garminconnect/*" ".venv/*" "frontend/node_modules/*" "*/__pycache__/*" "__pycache__/*" \
     ".pytest_cache/*" ".ruff_cache/*" ".git/*" "share/*" "*.db" "*.db-shm" "*.db-wal" "*.zip" ".DS_Store" "*/.DS_Store" \
     "*.log" "tests/*.zip"
echo "Wrote $OUT ($(du -h "$OUT" | cut -f1)). Recipient: unzip, then run ./run.sh"
