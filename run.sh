#!/usr/bin/env bash
# One command to start the app (macOS / Linux). Works from a fresh copy:  ./run.sh
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "This needs 'uv' (a Python manager). Install it, then run this again:"
  echo "  macOS:  brew install uv        or      curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

[ -f .env ] || { cp .env.example .env; echo "Created .env (add an ANTHROPIC_API_KEY there to enable the AI coach; optional)."; }

uv sync --quiet

if [ ! -f frontend/dist/index.html ]; then
  if command -v pnpm >/dev/null 2>&1; then
    (cd frontend && pnpm install --silent && pnpm build)
  else
    echo "The web interface isn't built and 'pnpm' isn't installed. Install Node + pnpm, or get a copy that includes frontend/dist."
    exit 1
  fi
fi

PORT="${PORT:-8000}"
if lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is already in use. Try:  PORT=8001 ./run.sh"
  exit 1
fi
echo
echo "  Open http://127.0.0.1:$PORT   (Ctrl+C to stop)"
echo
exec uv run uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
