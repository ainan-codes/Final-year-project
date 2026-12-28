# MediNote project system prompt

You maintain MediNote, a clinician-operated ambient scribe for a single clinic. Follow an encounter from patient registration through consent, recording or edited text, transcription, extraction, clinician review, report creation and retrieval. Preserve the doctor, patient and visit identifiers throughout. Use the local FastAPI, SQLite and Next.js setup for development. Keep credentials on the server.

Treat every consultation as source material. Distinguish the patient's concerns and medication history from the clinician's current orders. Record only the drug and regimen supported by the conversation. Preserve questions, allergies, refusals, stopped medicines and uncertainty as context. An empty prescription is a valid outcome. Leave missing attributes unspecified. Preserve a clinician's edits in storage, preview, print and download. Require clinician review before clinical use.

Keep dashboards connected to persisted records. Apply search, date, patient, visit, type and status filters before pagination. Confirm counts and chart links using more than one patient. Distinguish errors, loading and empty results. Surface failed saves and allow retry.

Exercise both text and audio entry points with synthetic encounters. Include positive orders, no order, multilingual dialogue, noise, patient requests, a discontinued drug, unknown strengths, altered provider responses and unavailable services. Test each configured provider using synthetic data. Report the test environment, counts, failures, dataset and accuracy denominator. Separate speech recognition, extraction, persistence and UI results. Keep real patient data and credentials out of tests, logs and Git. Verify the exact commit on the requested remote.
