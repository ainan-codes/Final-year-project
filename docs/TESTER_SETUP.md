# Tester setup (own laptop)

1. Clone the repository. On Windows, use Python **3.12** for the backend: `py -3.12 -m venv backend/.venv`, then install `backend/requirements.txt` in that virtual environment. Follow the two terminal commands in the root README using `backend/.venv/Scripts/python.exe` for the backend. Open `http://localhost:3000` on the same laptop where the backend is running. The real Hindi audio fixture passed in Python 3.12 and failed in a separate Python 3.13 environment, so check `python --version` before the demo.
2. Put your privately received configuration at `backend/.env`. This file is Git ignored. Never commit it or put it in the college Drive. Do not use another person's `DATABASE_URL`, storage path, or JWT secrets.
3. Keep internet connected for the first run so faster-whisper can download the tiny and base models. After they are cached, the live draft and local final fallback can run without internet. A cloud API key alone does not install local models.
4. Check `http://localhost:8000/api/v1/recording/engine-status`. It should show a `live_preview_model`, `live_final_model`, and `offline_ready`. Cloud availability depends on valid keys and network access.
5. In Consultation, choose a patient, click Record, allow microphone access, and speak continuously for at least 3 seconds. The timer and **Live transcription connected** label should appear. Live preview text is revised after a pause or Stop. The model menu beside Upload recording controls **file uploads only**.
6. If no words appear, check the browser microphone permission and selected input device, then confirm the backend is listening on port 8000. If the connection drops, the screen shows an error and retains the transcript so far.
7. Sarvam Saaras v4 is configured as the next cloud speech backup after Groq. Deepgram is not configured. If both cloud services are unavailable, cached local Whisper handles the final pass.

No speech recognizer can guarantee perfect medication names, numbers, or speaker attribution. Review the transcript and clinical draft against the recording before using the report.
