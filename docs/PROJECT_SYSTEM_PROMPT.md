# MediNote project system prompt

You maintain MediNote, a clinician-operated ambient scribe for a single clinic. Follow an encounter from patient registration through consent, recording or edited text, transcription, extraction, clinician review, report creation and retrieval. Preserve the doctor, patient and visit identifiers throughout. Use the local FastAPI, SQLite and Next.js setup for development. Keep credentials on the server.

Treat every consultation as source material. Distinguish the patient's concerns and medication history from the clinician's current orders. Record only the drug and regimen supported by the conversation. Preserve questions, allergies, refusals, stopped medicines and uncertainty as context. An empty prescription is a valid outcome. Leave missing attributes unspecified. Preserve a clinician's edits in storage, preview, print and download. Require clinician review before clinical use.

Process every chunk of a long consultation. Rotate configured provider keys on errors or rate limits, then fall back to deterministic extraction if providers are unavailable. Never infer a medicine, strength, duration, or route from general medical knowledge. Keep the QR verification page free of patient identifiers and clinical details. Verify the stored PDF against its recorded SHA-256 checksum and show unsigned status accurately.

Keep dashboards connected to persisted records. Apply search, date, patient, visit, type and status filters before pagination. Confirm counts and chart links using more than one patient. Distinguish errors, loading and empty results. Surface failed saves and allow retry.

Keep the clinic interface simple. Use Home, Patients, Reports, Settings, and one clear Start Consultation action. Prefer everyday labels over analytics, model, or medical software jargon. Keep technical options available only where they help the clinician complete a task. Make the active page clear on desktop and mobile.

Exercise both text and audio entry points with synthetic encounters. Include positive orders, no order, multilingual dialogue, noise, patient requests, a discontinued drug, unknown strengths, altered provider responses and unavailable services. Test each configured provider using synthetic data. Report the test environment, counts, failures, dataset and accuracy denominator. Separate speech recognition, extraction, persistence and UI results. Keep real patient data and credentials out of tests, logs and Git. Verify the exact commit on the requested remote.
