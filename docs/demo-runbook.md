# MediLab exam demo

The local app is available at `http://127.0.0.1:3000`; the API health check is `http://127.0.0.1:8000/health`. Keep both backend and frontend running during the demo. See [README](../README.md) for the two-terminal startup commands and seeded demo login.

1. Sign in as the demo doctor. From Home, choose **Start Consultation** and select a starter patient.
2. For the long-text example, run `cd backend` then `.venv\Scripts\python -m scripts.demo_long_consultation`. The command prints the path of a synthetic 7,249-word transcript in the system temporary folder. Paste it into the consultation transcript field.
3. Click **Extract Note & Rx**. Review the extracted medicines: **Cetirizine** and **Dolo** should be present; historical **Aspirin** and stopped **Paracetamol** should be absent.
4. Click **Generate Report & Open Rx Editor**. Review the prescription, sign the report, and open its QR verification destination. The verification page confirms the stored signed PDF without revealing patient details.
5. For audio, upload a synthetic audio clip, wait for transcription, review its words, then extract and review again. The live cloud route requires provider quota and internet; the configured local route can be used when cloud calls are unavailable.

During a long audio upload, a cloud transcription error or empty result switches that chunk and the remaining chunks to local Whisper while keeping earlier text. Keep the laptop running during an active recording: a backend process restart is different from an API rate limit and can interrupt the live session.

The report and [system prompt](PROJECT_SYSTEM_PROMPT.md) describe the clinician review rule. The [validation report](testing/clinic-validation.md) lists measured test results and known limits. Do not use the demo as evidence of clinical accuracy with real patients.
