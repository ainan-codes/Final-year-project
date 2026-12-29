"""Generate and verify a synthetic, roughly hour-length consultation for the demo."""

import argparse
import asyncio
import tempfile
import time
from pathlib import Path

from app.core.config import settings
from app.services.llm import (
    HybridClinicalLLMService,
    _chunk_clinical_clauses,
    filter_clinical_transcript,
)


def build_transcript() -> str:
    lines = [
        "Patient: I still have cough and headache in the evening. Doctor: I will check your "
        "temperature, breathing, and hydration today."
    ] * 360
    lines.insert(15, "Patient: I took Aspirin last month. Should I use it again?")
    lines.insert(100, "Doctor: Take Paracetamol 500 mg twice daily after food for five days.")
    lines.insert(240, "Doctor: Take Cetirizine 10 mg at night for five days.")
    lines.append(
        "Doctor: Stop Paracetamol. Take Dolo 650 mg three times a day after food for three days."
    )
    return "\n".join(lines)


async def run(live: bool) -> int:
    transcript = build_transcript()
    output = Path(tempfile.gettempdir()) / "medilab-long-consultation-demo.txt"
    output.write_text(transcript, encoding="utf-8")

    filtered = filter_clinical_transcript(transcript)
    chunks = _chunk_clinical_clauses(filtered["clinical_focus_lines"])
    if not live:
        settings.LLM_PROVIDER_ORDER = "deterministic"

    service = HybridClinicalLLMService()
    started = time.perf_counter()
    result = await service.extract_clinical_bundle(transcript)
    elapsed = round(time.perf_counter() - started, 2)
    medicines = [item["name"] for item in result["prescription"]["medications"]]
    expected = {"Cetirizine", "Dolo"}
    passed = set(medicines) == expected

    print("Synthetic transcript:", output)
    print("Words:", len(transcript.split()), "Clinical chunks:", len(chunks))
    print("Provider used on last chunk:", service.last_provider_used)
    print("Seconds:", elapsed)
    print("Active doctor orders:", ", ".join(medicines) or "none")
    print("Expected active orders:", ", ".join(sorted(expected)))
    print("Grounding check:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use configured AI providers")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.live)))
