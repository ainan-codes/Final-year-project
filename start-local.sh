#!/usr/bin/env bash
set -euo pipefail

# Launch MediLab (MediNote-AI) locally WITHOUT Docker on macOS / Linux (with Ollama auto-start).
# Usage: ./start-local.sh [--setup-only] [--skip-ollama] [--ollama-model MODEL]

SETUP_ONLY=false
SKIP_OLLAMA=false
CLI_OLLAMA_MODEL=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --setup-only) SETUP_ONLY=true; shift ;;
    --skip-ollama) SKIP_OLLAMA=true; shift ;;
    --ollama-model) CLI_OLLAMA_MODEL="${2:-}"; shift 2 ;;
    *) shift ;;
  esac
done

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

OLLAMA_URL="http://127.0.0.1:11434"
TARGET_OLLAMA_MODEL="${CLI_OLLAMA_MODEL:-llama3.2:3b}"
if [[ -f "$BACKEND_ENV" ]]; then
  ENV_OLLAMA_URL="$(grep -E '^\s*OLLAMA_BASE_URL=' "$BACKEND_ENV" | head -n1 | cut -d= -f2- | tr -d '"' | tr -d "'" | xargs || true)"
  ENV_OLLAMA_MODEL="$(grep -E '^\s*OLLAMA_MODEL=' "$BACKEND_ENV" | head -n1 | cut -d= -f2- | tr -d '"' | tr -d "'" | xargs || true)"
  [[ -n "$ENV_OLLAMA_URL" ]] && OLLAMA_URL="${ENV_OLLAMA_URL%/}"
  [[ -z "$CLI_OLLAMA_MODEL" && -n "$ENV_OLLAMA_MODEL" ]] && TARGET_OLLAMA_MODEL="$ENV_OLLAMA_MODEL"
fi

if [[ "$SKIP_OLLAMA" != "true" ]]; then
  echo "==> Checking Local Ollama LLM ($OLLAMA_URL)..."
  if command -v ollama >/dev/null 2>&1; then
    if ! "$VENV_PYTHON" -c "import urllib.request; urllib.request.urlopen('$OLLAMA_URL/api/tags', timeout=2)" >/dev/null 2>&1; then
      echo "    Starting Ollama daemon..."
      nohup ollama serve >/tmp/medilab-ollama.log 2>&1 &
      for _ in $(seq 1 12); do
        sleep 1
        if "$VENV_PYTHON" -c "import urllib.request; urllib.request.urlopen('$OLLAMA_URL/api/tags', timeout=2)" >/dev/null 2>&1; then
          break
        fi
      done
    fi
    if "$VENV_PYTHON" -c "import urllib.request, json, sys; data=json.load(urllib.request.urlopen('$OLLAMA_URL/api/tags', timeout=2)); sys.exit(0 if any(m.get('name')=='$TARGET_OLLAMA_MODEL' for m in data.get('models', [])) else 1)" >/dev/null 2>&1; then
      echo "    Ollama ready with model: $TARGET_OLLAMA_MODEL"
    else
      echo "    Pulling local Ollama clinical model '$TARGET_OLLAMA_MODEL' (first run only)..."
      ollama pull "$TARGET_OLLAMA_MODEL" || echo "    Warning: Failed to pull '$TARGET_OLLAMA_MODEL'; Groq/Gemini/Deterministic failover active."
    fi
  else
    echo "    Ollama not installed locally. Install from https://ollama.com or run: curl -fsSL https://ollama.com/install.sh | sh"
    echo "    Failover cascade remains active: Groq Cloud -> Gemini Keys -> Offline Deterministic."
  fi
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
echo "    (STT defaults to Local Whisper large-v3 on GPU/12GB+ RAM laptops; first run caches weights offline.)"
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
echo "    STT Cascade  : Local Whisper (large-v3 on GPU/12GB+ RAM, auto-tier on 8GB CPU) -> Groq Cloud Backup"
echo "    LLM Cascade  : Ollama ($TARGET_OLLAMA_MODEL when running) -> Groq -> Gemini -> Deterministic"
echo "    Demo Login   : doctor@hospital.com / DoctorPass123!"
echo "    Press Ctrl+C to stop both servers."
echo ""

cd "$FRONTEND_DIR"
npm run dev
