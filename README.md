# MediNote-AI (MediLab)

**AI-Powered Clinical Ambient Scribing & Digital Consultation Platform**

MediNote-AI captures doctor-patient consultations in real time, runs offline/local multilingual speech-to-text, filters out non-clinical small talk/noise, extracts doctor-dictated findings and prescriptions (with inline regimen editing and **clinician review of medication orders**), and generates printable PDF reports with QR verification.

**Runs 100% locally without Docker, PostgreSQL, Redis, MinIO, or system FFmpeg.**

---

## Key Features

- **Low-Latency Offline/Local Speech-to-Text (`faster-whisper`)**:
  - Uses Whisper `tiny` for live streaming PCM chunks and `base` for high-accuracy final multi-pass transcription.
  - Supports **English, Hindi, Hinglish, Malayalam, Tamil, Telugu, Kannada, Bengali, Marathi, Gujarati, Punjabi, Urdu**, plus **Auto-Detect Mix** for mid-consultation language switching (e.g., Hindi + English + Malayalam).
  - Decodes **WAV, MP3, OGG, WebM, and M4A** in-process via bundled `PyAV` (no external `ffmpeg` binary required).
- **Clinical vs. Noise Semantic Filter & Strict Doctor-Only Extraction**:
  - Automatically separates clinic chatter/small talk (traffic, tea, phone calls, greetings) into a reviewable *Filtered Off-Topic Lines* drawer while preserving vital signs, symptoms, complaints, and doctor-ordered medicines.
  - Uses transcript-backed medication extraction and flags drafts for clinician review, with full inline Rx editing (**medicine name, dosage, form, `times/day`, before/after food, duration, instructions**).
- **Patient Management & EMR**: Registration, phone duplicate check, allergy/condition badges, and consultation history.
- **PDF Prescription & Report Generation**: Pure-Python ReportLab PDF generator (no GTK3/Pango setup required) with embedded QR verification code and local file storage fallback.

---

## Tech Stack

| Layer | Local / Zero-Docker Default (Out of the Box) | Optional Cloud / Production Stack |
|---|---|---|
| **Backend** | FastAPI + Uvicorn (Python 3.11–3.13) | Gunicorn + Uvicorn Workers |
| **Database** | SQLite (`aiosqlite`, auto-created `medilab_local.db`) | PostgreSQL 15+ (`asyncpg` + Alembic) |
| **Storage** | Local disk (`./backend/storage`) | MinIO / S3 |
| **Speech-to-Text** | Local `faster-whisper` (`tiny` / `base`, CPU INT8 or CUDA) | Groq Whisper API / Google Speech |
| **Clinical Extraction** | Built-in deterministic/multilingual parser + filter | Local Ollama (`llama3.2:3b`) or Groq LLM |
| **PDF Reports** | ReportLab (pure Python, Windows/macOS/Linux fonts) | WeasyPrint |
| **Frontend** | Next.js 14 (App Router), TypeScript, Tailwind CSS, Zustand, React Query | — |

---

## Run Locally Without Docker (Windows / macOS / Linux)

A collaborator only needs **Git**, **Python 3.11–3.13**, and **Node.js 20+** — **Docker is NOT required**.

### Option 1: One-Command Launch

```bash
git clone https://github.com/ainan-codes/Final-year-project.git
cd Final-year-project
```

- **Windows (PowerShell)**:
  ```powershell
  .\start-local.ps1
  ```
  *(Or double-click `start-local.bat`. On a fresh presentation laptop, run `.\start-local.ps1 -InstallOllama` or `.\start-local.ps1 -OllamaModel qwen2.5:7b` to auto-start Ollama and pull the local LLM.)*
- **macOS / Linux**:
  ```bash
  chmod +x start-local.sh
  ./start-local.sh
  ```

The launcher creates `backend/.venv`, installs `backend/requirements.txt` and `frontend/node_modules`, starts the API on `http://127.0.0.1:8000`, and starts the frontend on `http://localhost:3000`.

### Option 2: Manual Two-Terminal Setup

**Terminal 1 — Backend API (`http://127.0.0.1:8000`)**

```bash
cd Final-year-project/backend
python -m venv .venv

# Windows:
.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — Frontend Web App (`http://localhost:3000`)**

```bash
cd Final-year-project/frontend
npm install
npm run dev
```

No `.env` or `.env.local` setup is required to start developing locally:
- Database defaults to SQLite (`backend/medilab_local.db`, auto-created on startup).
- Audio/PDF files default to `./backend/storage`.
- Frontend defaults API & WebSocket connections to `http://localhost:8000` / `ws://localhost:8000`.

---

## First Login & Offline Whisper Model Caching

On a fresh database (`AUTO_SEED_DEMO_DATA=true`, default), the backend automatically seeds:
- **Demo Doctor**: `doctor@hospital.com` / `DoctorPass123!`
- **Starter Patients**: `PAT-2026-00001` (Rahul Sharma) and `PAT-2026-00002` (Priya Nair)

> **Internet Note**: On the very first boot on a new laptop, keep internet connected once so `faster-whisper` automatically downloads and caches the `tiny` (~74 MB) and `base` (~145 MB) models under `~/.cache/huggingface/hub/`. Once cached, set `WHISPER_LOCAL_ONLY=true` in `.env` (or simply disconnect Wi-Fi) and transcription runs **100% offline**.

---

## Clinical workflow and evaluation

The clinic dashboard lists open consultations. Open a patient chart to review consultation history or patient-specific reports. Register or select a patient, record or enter the conversation, review the transcript and extracted orders, then open the prescription editor. Confirm the name and regimen before signing. The report uses the saved prescription, including an empty one.

The [exam demo guide](docs/demo-runbook.md) gives a tested synthetic long-consultation walkthrough. The [project system prompt](docs/PROJECT_SYSTEM_PROMPT.md) defines the implementation and review workflow. The [test report](docs/testing/clinic-validation.md) records the measured results and limitations.

For a collaborator running a clone on another laptop, follow the [tester setup guide](docs/TESTER_SETUP.md). Share any API credentials privately in their ignored `backend/.env` file.

## Running Tests

**Backend tests & lint** (inside `backend/` with `.venv` active):

```bash
ruff check app/ tests/ --select E9,F63,F7,F82,F401
pytest -q
```

**Frontend checks** (inside `frontend/`):

```bash
npm run type-check
npm run lint
npm test
```

---

## Presentation & Stronger Laptop Hardware / Failover Setup

For live demos on a GPU or multi-core presentation laptop, MediNote-AI cascades automatically across local and cloud tiers:

1. **Speech-to-Text (`WHISPER_AUTO_UPGRADE=true`)**:
   - **On a CUDA GPU laptop**: `WHISPER_MODEL=base` automatically upgrades to **`medium`** (`medium` / `small` local `faster-whisper`) for fast high-accuracy clinical dictation.
   - **On 8+ core CPUs**: automatically upgrades `base` to **`small`**.
   - **With `GROQ_API_KEY` / `GROQ_API_KEYS`**: uses `whisper-large-v3` / `whisper-large-v3-turbo` with automatic chunking (supports 1-hour+ recordings) and seamless local Whisper fallback per chunk.
2. **Clinical Extraction Cascade (`LLM_PROVIDER_ORDER=ollama,groq,gemini,deterministic`)**:
   - **Local LLM first (Ollama)**: Install [Ollama](https://ollama.com) and run `ollama pull llama3.2:3b` (or `qwen2.5:7b` / `llama3.1:8b` on stronger laptops).
   - **Groq Cloud failover**: Add one or more keys in `GROQ_API_KEY` / `GROQ_API_KEYS`.
   - **Gemini failover**: Add 2–3 comma-separated Google Gemini keys in `GEMINI_API_KEYS` (rotates automatically on `429`/quota errors across `gemini-2.5-flash` / `gemini-2.0-flash`).
   - **Offline safety net**: `DeterministicClinicalParser` can extract structured drafts locally when providers are unavailable. Recognition and extraction can miss or misinterpret speech. Compare each draft with the conversation before signing.

---

## Optional: Docker & PostgreSQL Production Stack

Docker (`docker-compose.yml` + `backend/requirements-optional.txt`) is optional and intended only for containerized deployments with PostgreSQL, Redis, MinIO, and WeasyPrint:

```bash
cp .env.example .env
docker compose up -d
# Optional: include local Ollama container too
docker compose --profile local-llm up -d
docker compose exec backend alembic upgrade head
```

---

## Project Structure

```
Final-year-project/
├── start-local.ps1 / .bat / .sh  # One-command local launchers (no Docker)
├── backend/
│   ├── app/
│   │   ├── api/v1/               # Auth, Patients, Visits, Recording, Extraction, Reports
│   │   ├── core/                 # Config, Security, Logging
│   │   ├── db/                   # SQLite/Postgres session & auto demo seeding
│   │   ├── models/               # SQLAlchemy ORM models
│   │   ├── schemas/              # Pydantic v2 schemas
│   │   └── services/             # Whisper STT + PyAV decode, Clinical Filter & LLM, ReportLab PDF, Storage
│   ├── alembic/                  # Optional PostgreSQL migrations
│   ├── tests/                    # Unit & integration tests + WAV/MP3/OGG/WebM/M4A fixtures
│   ├── requirements.txt          # Core cross-platform zero-Docker dependencies
│   └── requirements-optional.txt # Optional Postgres/Redis/Celery/WeasyPrint/GCP deps
└── frontend/
    ├── src/
    │   ├── app/                  # Next.js App Router pages (dashboard, patients, recording, visits)
    │   ├── components/           # UI, Patient, Consultation & Recording components
    │   ├── hooks/                # Audio recorder, WebSocket & transcription hooks
    │   └── lib/                  # Axios API client & utilities
    └── tests/                    # Vitest unit tests & Playwright E2E specs
```
