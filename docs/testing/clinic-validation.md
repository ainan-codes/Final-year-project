# MediLab Clinic Validation Report

Measured verification results after applying the clinician-reviewed workflow changes defined in [`docs/PROJECT_SYSTEM_PROMPT.md`](../PROJECT_SYSTEM_PROMPT.md).

## Test Environment

- **OS:** Windows (`win32`)
- **Backend:** Python `3.12.4`, `pytest 9.2.0`, `faster-whisper 1.2.1`, SQLite local setup (`backend/.venv`)
- **Frontend:** Node.js `v22.22.1`, npm `10.9.4`, Next.js `14.1.0`, TypeScript `5.3.3`, Vitest `1.2.2`, ESLint `8.56.0`
- **Dataset:** Synthetic text encounters and local synthetic audio fixtures in `backend/tests/fixtures/audio/` (no real patient data or credentials).

## Summary Counts

| Suite | Command | Total | Passed | Failed | Duration |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Backend unit + integration + security | `pytest -q` | 404 | 401 | 3 | 424.22s |
| Focused patient and report workflow | `pytest -q tests/unit/test_grounded_prescriptions.py tests/integration/test_patients_api.py tests/integration/test_visits_analytics_report_edit.py tests/integration/test_extraction_api.py tests/integration/test_reports_api.py` | 85 | 85 | 0 | 72.57s |
| Grounded prescription regressions | `pytest tests/unit/test_grounded_prescriptions.py` | 18 | 18 | 0 | (included above) |
| Frontend TypeScript | `npx tsc --noEmit` | — | pass | 0 errors | 32s |
| Frontend lint | `npm run lint` | — | pass | 0 warnings/errors | — |
| Frontend unit tests | `npm run test` (`vitest run`) | 51 | 51 | 0 | 55.72s |
| Playwright Chromium | `playwright test --project=chromium` | 46 | 45 | 1 | ~2.8m |

## Measured Accuracy

- Medication name decisions on the 16 synthetic transcript cases were 16/16 (100%). This is a regression sample, not an estimate of clinical performance.
- The three failed backend audio cases and the failed browser upload prevent a reliable end-to-end speech-to-prescription accuracy percentage. A clinician-labeled audio corpus is still needed.
- The extraction confidence values are heuristic scores based on populated fields. They are not calibrated accuracy probabilities.

## Results by Layer

### 1. Extraction & Grounded Prescriptions (Passed)

- `tests/unit/test_grounded_prescriptions.py`: **18 / 18 passed** (accuracy denominator: 16 parameterized transcript cases + 1 provider-tampering guard + 1 empty-prescription PDF check).
- `tests/unit/test_extraction.py`: **all passed** (21 tests).
- `tests/integration/test_extraction_api.py`: **all passed** (15 tests).
- Verified behaviors:
  - Distinguishes patient history, questions, allergies, refusals, stopped medicines, and uncertainty from current clinician orders.
  - Rejects provider-fabricated drugs, altered dosages, and unmentioned durations/routes.
  - Preserves empty clinician-reviewed prescriptions in ReportLab PDF output.
  - Unbiased initial Whisper prompt no longer injects drug names or alters spoken BP values (e.g., `120 bar 18` stays `120/18`, not `120/80`).

### 2. Persistence, Security & Reports (Passed)

- `tests/integration/test_patients_api.py`: **all passed in the earlier full run** (34 tests, including `test_directory_combines_full_name_status_and_pagination`).
- `tests/integration/test_reports_api.py`: **all passed** (17 tests).
- `tests/integration/test_visits_analytics_report_edit.py`: **all passed**.
- `tests/integration/test_pipeline_security_and_persistence.py`: **all passed** (3 tests).
- `tests/security/test_security.py`: **all passed** (18 tests).
- `tests/unit/test_report.py`: **all passed** (19 tests).
- `tests/integration/test_recording_api.py`: **all passed** (21 tests).
- `source_transcript` column is added via migration `backend/alembic/versions/20261229_000003_visit_source_transcript.py` and mirrored by SQLite startup guard in `app/db/session.py`.
- Note: `alembic current` prints no stamped revision on the local SQLite database initialized via `Base.metadata.create_all`; Docker dev compose (`docker-compose.dev.yml`) now runs `alembic upgrade head` before `uvicorn`.

### 3. Speech Recognition / Local Whisper (3 Failures — Unbiased Small/Base Models)

All **3 / 404** backend failures are in real-audio local Whisper tests using `tiny` or `base` models after removing the drug-name-biased initial prompt:

1. `tests/integration/test_audio_multilingual_switch_matrix.py::test_english_hindi_hinglish_extraction_accuracy_from_real_audio`
   - **Observed:** `h_meds == []` (expected `"Dolo"` from `hinglish_mix_rx.wav` using `WHISPER_MODEL=tiny`).
   - **Cause:** Local `tiny` Whisper without drug-name prompt biasing mis-transcribed the drug name; grounded extraction intentionally declined to fabricate `"Dolo"`.
2. `tests/integration/test_audio_multilingual_switch_matrix.py::test_websocket_midstream_language_rate_format_pause_and_silence_switching`
   - **Observed:** Transcript contained `"Take tablet, 00615 milligrams 3 times a day after food for 3 days."` (assertion expected `"dolo"` or `"doctor"`).
   - **Cause:** Same unbiased `tiny` STT limitation on `hinglish_mix_rx.wav`.
3. `tests/integration/test_mixed_language_and_noise_filter.py::test_auto_detect_end_to_end_real_audio_multilingual_fixtures`
   - **Observed:** `res_sw.detected_languages == ['en']` on `switch_en_pause_hi.wav` with `model_size="base"` (assertion expected both `'en'` and `'hi'`).
   - **Cause:** Auto-detection sensitivity with the unbiased prompt on the `base` model.

### 4. UI / Frontend

- Type-check (`npx tsc --noEmit`): **0 errors**.
- Lint (`next lint`): **0 warnings, 0 errors**.
- Unit tests (`vitest run`): **6 / 6 files, 51 / 51 tests passed**.
- Playwright Chromium E2E: 45 / 46 passed in the full run. The remaining multilingual audio upload workflow failed because the second transcription did not finish within the 75-second assertion window. A focused rerun reproduced the failure.

## Limitations & Follow-Up

- Local Whisper `tiny`/`base` without prompt biasing struggles on Hinglish brand names (`Dolo 650`) and short mid-stream EN/HI language switches. Larger Whisper models (`small`/`medium`/`large-v3`) or configured cloud providers (Sarvam clip endpoint up to 30s / Groq) should be evaluated separately with synthetic audio before clinical use.
- Live external provider calls (Sarvam, Groq, Gemini, Ollama) were **not** exercised with real API keys in this automated validation pass.
- Real-world clinician review remains mandatory before any generated prescription or report is used clinically.
- The full 404-test backend run predates the final persistence migration and Sarvam endpoint changes. The focused follow-up suite covers patient, extraction, visit, and report persistence. The Sarvam endpoint remains unverified with a live key.

## Follow-up validation, 2026-12-29

- Long consultation and report integrity suite: `pytest -q tests/unit/test_long_consultation_and_qr_integrity.py tests/unit/test_grounded_prescriptions.py tests/integration/test_reports_api.py` passed **40/40**, including the public verification privacy case.
- Simulated 27-chunk consultations reached the provider on every chunk for direct Groq, direct Gemini, and the hybrid fallback path. This verifies routing past the old 8- or 24-chunk limits; it does not measure clinical extraction quality for a real hour-long conversation.
- A report integrity test accepted the original PDF and rejected modified or missing PDF bytes. The public verification endpoint test confirmed that patient name, patient ID, diagnosis, and complaint are absent from its response.
- Frontend after the QR page changes: `tsc --noEmit` passed, `next lint` passed, `vitest run` passed **51/51**, and `next build` compiled and generated all **15/15** static pages.
- The simulated Ollama/Groq/Gemini multi-key cascade and long-consultation integration selection passed **3/3**.
- Local health check after restarting the updated servers: API `/health`, web `/`, and web `/verify/RPT-MISSING` each returned HTTP **200**. The missing QR page still requires a browser to call the API to show its not-found state.
- The configured Groq and Gemini key fields in the local ignored `backend/.env` were empty during this pass. Multi-key failover was exercised with synthetic keys and mocked responses; no live provider accuracy or latency claim is made.

## Simplified clinic interface follow-up

- Removed the Practice Metrics destination from the sidebar and quick actions. Existing `/analytics` bookmarks redirect to Home. The dashboard still shows simple patient, consultation, report, and open-visit counts from persisted data.
- Simplified the consultation entry screen to three steps and plain language. Audio quality choices retain the same underlying transcription options; the cloud option appears only when configured.
- Frontend `npm run type-check` and `npm run lint` passed with no errors or warnings. `npm run build` passed and generated all 15 static pages.
- Playwright Chromium navigation and consultation suite passed **15/15** against the local production build. This includes desktop navigation, mobile menu, old analytics redirect, patient selection, and visible recording controls after selection.
- After the final Home wording cleanup, the production build passed again, the navigation subset passed **3/3**, and local web `/` and API `/health` returned HTTP **200**.
- The earlier full-suite audio transcription and multilingual browser failures remain open. These UI checks do not establish clinical accuracy or a flawless end-to-end audio workflow.

## Exam demo validation, 2026-12-29

- **Local services:** Next.js on `http://127.0.0.1:3000`, FastAPI on `http://127.0.0.1:8000`.
- **Live provider checks:** Five distinct supplied Groq keys were checked against `/models`: four returned HTTP 200, one returned HTTP 401 and was removed from the ignored local configuration. One supplied Gemini key returned HTTP 200. The configured Gemini model was switched to an available model after the former model returned HTTP 404. A synthetic extraction with an intentionally invalid Groq key successfully fell back to Gemini. No keys are stored in Git.
- **Long text:** A synthetic 7,249-word consultation was split into nine clinical chunks. The deterministic extraction completed in 2.22 seconds and a prior live Groq/Gemini extraction completed in 22.02 seconds. Both returned only active clinician orders, Cetirizine and Dolo; historical Aspirin and discontinued Paracetamol were excluded. Provider latency and quotas vary.
- **Browser workflow:** Chromium Playwright long-consultation test passed **1/1** in 45.2 seconds. It pasted the same synthetic conversation, checked the two named medicines and the stopped drug, generated a report, signed it, then verified the stored report through its QR destination.
- **Audio:** A focused Chromium multilingual audio upload, extraction, report signing, and QR workflow passed **1/1** after the extraction/report race fix. Live Groq transcription recognized synthetic English Paracetamol audio and Hinglish Dolo audio; the latter was returned in Devanagari and then grounded to Dolo by the strict parser. These are individual fixtures, not a speech accuracy benchmark.
- **Backend:** Focused extraction, report, prescription grounding, and save-concurrency suite passed **56/56** in 42.83 seconds. The report regression includes a 25 KB diet guidance field, which now splits across PDF pages. Frontend `npm run type-check` passed with zero errors. The previous full backend and UI suite counts above are historical and were not repeated after these changes.
- **Accuracy scope:** The 16 synthetic medication decision cases in `test_grounded_prescriptions.py` remain 16/16. The browser long consultation is one additional synthetic case with two expected active drug names. There is no measured real-world clinical accuracy percentage. A clinician must verify the transcript, prescription, and final report before use.

## Mixed-language audio follow-up, 2026-12-29

- **Full backend suite:** `python -m pytest -q --tb=short` passed **415/415** in **326.73 seconds** on the local Windows/Python 3.12 setup. This supersedes the earlier 401/404 result above; the three audio failures described there passed in this run.
- **Final audio quality:** The real-audio exact-order tests now use the `base` model for committed transcription and `tiny` for live drafts. A measured 12.29-second Hinglish fixture lost the drug name with `tiny` and with a forced Hinglish prompt on `base`; unbiased `base` auto decoding retained **Dolo 650 mg**. The test therefore measures the committed path, while the UI still allows review of the live draft.
- **Language changes:** For 15–45 second auto-language clips, the local decoder now checks clear pause-separated turns when one-shot decoding reports only one language. The 27.18-second English/Hindi fixture recovered both language labels and its spoken order.
- **Duplicate orders:** A repeated English/Hindi mention of Paracetamol no longer creates an extra prescription row when one mention lacks a usable dose. A later explicit order after a stop can still be recorded. These cases are covered by two new prescription regression tests.
- These tests use synthetic audio and transcriptions. They show that the supplied fixtures work on this machine; they do not establish performance on real patients, accents, microphones, or background noise.
- **Full browser suite:** `npx playwright test --project=chromium --reporter=line` passed **50/50** in **2.7 minutes** against the local production web server and restarted API. This supersedes the earlier 45/46 Chromium result above. It includes authentication, navigation, patients, recording controls, multilingual uploads, long consultation extraction, report signing, and QR verification.
- Frontend `npm run type-check` and `npm run lint` also passed after the follow-up, with zero TypeScript errors and zero lint warnings or errors.

## Provider interruption follow-up, 2026-12-29

- Local configuration contains four Groq keys and one Gemini key. Speech order is Groq then local Whisper, and extraction order is Groq, Gemini, optional Ollama, then the strict deterministic parser. Additional distinct keys can be added to the ignored `backend/.env` without changing code.
- A synthetic three-chunk audio test now covers both a Groq error on chunk two and an empty Groq transcript on chunk two. In both cases, earlier text remains in order, the failed and remaining chunks use local Whisper, and the result contains all three expected chunks. Both cases passed **2/2**.
- The focused Whisper and recording API suite passed **32/32** in **65.91 seconds** after the per-upload retry optimization. The previous **415/415** full backend suite and **50/50** Chromium suite predate this small follow-up.
- This behavior covers provider failure during a running upload. It does not make an active live recording durable across a backend process or machine restart.

## One-hour recording and interface follow-up, 2026-12-29

- A synthetic **3,601-second compressed MP3** was accepted by `/recording/transcribe-async` and completed through the polling endpoint. The test substitutes the transcription engine after upload, so it validates file transfer, background-job completion, and duration handling rather than real one-hour speech accuracy.
- A separate **3,601-second chunk timeline** test put synthetic speech at the beginning and at the one-hour mark. The cloud chunk path retained both in order and assigned the final segment a 3,600-second start time.
- A **3,600-second live PCM buffer** test added 60 one-minute chunks and produced a WAV whose duration remained 3,600 seconds. This validates buffer retention; the existing midstream WebSocket integration test covers live start, pause, language changes, stop, persistence, report, and QR on shorter real audio.
- Explicit offline quality choices now route to local Whisper first. The clinic recording screen uses plain workflow headings and clearer cloud/offline labels, names upload processing separately, and exposes processing progress to assistive technology. Frontend type-check, lint, and production build passed; the focused backend recording and speech suite passed **37/37**.
- A backend or browser process restart during an active live session can still interrupt that session. The one-hour tests do not establish transcription accuracy for a real one-hour doctor-patient recording; that requires a labeled long audio corpus and clinician review.
- Production frontend `npm run build` compiled and generated **15/15** pages. Focused Chromium browser checks passed **16/16** across the long consultation, multilingual uploads and switching, and recording screen after updating the expected step wording. The old production server briefly served a blank page while the build rewrote its files; restarting the web server from the completed build resolved it. The final screenshots were reviewed at 1440×900.
# 29 December 2026: transcription backup and presentation check

- The focused Whisper suite passed **14/14**. It includes a synthetic three-chunk upload where Groq fails on chunk two, Deepgram supplies chunks two and three, and the final text preserves order. This validates fallback control flow; it does not establish speech recognition accuracy.
- The combined Whisper and recording API suite passed **36/36** after the final adapter change.
- Deepgram and Sarvam adapters are configured as optional STT backups. Neither provider has a key in the local ignored `backend/.env`, so neither was live tested. Sarvam REST clips are limited to 30 seconds; the long upload path splits failed cloud chunks into 25-second clips before calling it.
- Local Whisper remains available for live drafts and offline STT. The rule based clinical extractor is the final offline fallback. Ollama is only a local LLM option when its application, model, and service are installed and running; this report does not claim that an offline LLM is ready.
- The supplied presentation template was rebuilt with MediNote-AI content as a 19-page PDF under `Downloads/final year project`. The cover includes Dr. Daniel Fransis Selvaraj J and the four supplied presenter names and roll numbers.
- The previously measured **415/415 backend** and **50/50 Chromium** full-suite results predate these STT changes. No real patient audio accuracy percentage is available. A clinician must review the transcript and medication orders.

## 30 December 2026: collaborator model display and live status

- Full backend suite under the app's Python 3.12.4 virtual environment passed **422/422** in **956.25 seconds**. This includes the real Hindi fixture that failed in a separate Python 3.13 environment.
- Production frontend build and TypeScript check passed. A Chromium browser check on localhost passed **1/1** after selecting a patient; it verified the live preview label and the Groq, Whisper base, and Whisper tiny choices.
- Backend status/failover focused checks passed **5/5**. The restarted `/api/v1/recording/engine-status` reported `faster-whisper-tiny` for live preview, `groq-whisper-large-v3` for the English final path, and cached local `base`, `small`, and `tiny` models on this machine.
- A Python 3.13 backend run was interrupted after it reported two failures in the mixed-language test file. A rerun through the first failing case gave **30 passed, 1 failed**: a local Whisper `base` Hindi fixture produced mostly Urdu-script text, so the strict parser did not identify the expected fever and cough diagnosis. A local `small` run also missed parts of that fixture. The same real-audio fixture **passed 1/1** under the app's Python 3.12 virtual environment, so results depend on the installed speech stack. The Groq-first live final path and its local backup were verified through focused control-flow tests. Real microphone accuracy still requires labeled recordings.
- The collaborator gets a separate Git-ignored `backend/.env` with project API credentials and new local app secrets. At the time of this first check, Deepgram and Sarvam were unconfigured. Sarvam was added and tested in the follow-up below; Deepgram still lacks a key.

## 30 December 2026: Sarvam backup live check

- A privately supplied Sarvam key was added to the ignored local and tester environment files. The configured model is `saaras:v4`; Groq remains the first final-transcription provider, followed by Sarvam when Deepgram has no key, then local Whisper.
- A real Sarvam API call on the synthetic Hindi fixture returned nonempty text in **3.79 seconds**. A second call with a simulated Groq failure returned nonempty text from `sarvam-saaras-v4` in **2.47 seconds**. These are two calls, not a reliability or accuracy benchmark.
- The focused backend Whisper suite passed **15/15**, including a new mocked Groq-to-Sarvam live commit regression. The production frontend build passed, and a Chromium localhost check passed **1/1**, including the visible Saaras v4 upload option.
- The live preview still uses local faster-whisper. Sarvam handles committed audio segments and uploaded clips, with the provider's short-clip limit. The clinical relevance filter is deterministic text logic; clinical extraction primarily uses Groq `openai/gpt-oss-120b`, then Gemini and local fallbacks according to the configured order. It does not use Sarvam for clinical filtering.

## Final demo readiness audit

- Both localhost services were listening on ports 3000 and 8000. The engine-status API reported Groq Whisper, Sarvam Saaras v4, cached local Whisper tiny/base/small, Groq clinical extraction with four keys, Gemini with one key, and deterministic clinical parsing. Deepgram has no key and Ollama was not detected.
- Live provider probes returned nonempty text from Groq Whisper on a synthetic audio fixture and a structured clinical bundle from Gemini. The earlier Sarvam live call and simulated Groq-to-Sarvam fallback passed.
- Five Chromium end-to-end demo checks passed. They cover a 7,000+ word synthetic conversation, active versus stopped medicines, report signing and QR verification, language/microphone switching, audio uploads, nonmedical chatter filtering, and model visibility.
- With both cloud speech services deliberately failed, the local `faster-whisper-small` final pass produced text on an English fixture. A short Telugu fixture reached the same offline engine but returned empty text. Offline recognition therefore cannot be presented as reliable for every language or recording; review the transcript before using it.
- The consultation UI now displays the engine reported by each received transcript segment, so a cloud-to-Sarvam or local switch is visible during the demo.

