#!/usr/bin/env bash
set -euo pipefail

# Launch MediLab (MediNote-AI) locally WITHOUT Docker on macOS / Linux.
# Usage: ./start-local.sh [--setup-only]

SETUP_ONLY=false
if [[ "${1:-}" == "--setup-only" ]]; then
  SETUP_ONLY=true
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$SCRIPT_DIR/backend"
FRONTEND_DIR="$SCRIPT_DIR/frontend"
VENV_DIR="$BACKEND_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
ENV_EXAMPLE="$SCRIPT_DIR/.env.example"
BACKEND_ENV="$BACKEND_DIR/.env"

resolve_python() {
  for candidate in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)' >/dev/null 2>&1; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  echo "Error: Python 3.11-3.13 is required. Please install it and retry." >&2
  exit 1
}

echo "==> Checking prerequisites (no Docker required)..."
BASE_PY="$(resolve_python)"
echo "    Python: $("$BASE_PY" --version) ($BASE_PY)"

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "Error: Node.js 20+ and npm are required. Install from https://nodejs.org/" >&2
  exit 1
fi
echo "    Node  : $(node -v)"

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "==> Creating Python virtual environment in backend/.venv..."
  "$BASE_PY" -m venv "$VENV_DIR"
fi

if ! "$VENV_PYTHON" -c "import fastapi, uvicorn, aiosqlite, faster_whisper, reportlab, av" >/dev/null 2>&1; then
  echo "==> Installing backend Python dependencies..."
  "$VENV_PYTHON" -m pip install --upgrade pip
  "$VENV_PYTHON" -m pip install -r "$BACKEND_DIR/requirements.txt"
fi

if [[ ! -f "$BACKEND_ENV" && -f "$ENV_EXAMPLE" ]]; then
  echo "==> Creating backend/.env from .env.example (SQLite + local storage defaults)..."
  cp "$ENV_EXAMPLE" "$BACKEND_ENV"
fi

if [[ ! -d "$FRONTEND_DIR/node_modules" ]]; then
  echo "==> Installing frontend npm packages..."
  (cd "$FRONTEND_DIR" && npm install)
fi

if [[ "$SETUP_ONLY" == "true" ]]; then
  echo "==> Setup complete (--setup-only). Run ./start-local.sh to start both servers."
  exit 0
fi

BACKEND_PID=""
cleanup() {
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" >/dev/null 2>&1; then
    echo "==> Stopping backend server (PID $BACKEND_PID)..."
    kill "$BACKEND_PID" >/dev/null 2>&1 || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "==> Starting Backend API on http://127.0.0.1:8000 ..."
echo "    (First run downloads local Whisper models ~74MB-145MB once; subsequent runs work offline.)"
(cd "$BACKEND_DIR" && "$VENV_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
BACKEND_PID=$!

for _ in $(seq 1 90); do
  if ! kill -0 "$BACKEND_PID" >/dev/null 2>&1; then
    echo "Error: Backend process exited unexpectedly." >&2
    exit 1
  fi
  if "$VENV_PYTHON" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" >/dev/null 2>&1; then
    echo "    Backend ready!"
    break
  fi
  sleep 1
done

echo ""
echo "==> MediLab Local URLs:"
echo "    Frontend App : http://localhost:3000"
echo "    Backend Docs : http://127.0.0.1:8000/docs"
echo "    Demo Login   : doctor@hospital.com / DoctorPass123!"
echo "    Press Ctrl+C to stop both servers."
echo ""

cd "$FRONTEND_DIR"
npm run dev
