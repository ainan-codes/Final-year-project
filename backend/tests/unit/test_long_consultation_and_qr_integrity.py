"""Regression checks for long consultations and public report integrity."""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import llm
from app.services.report import ReportService


@pytest.mark.asyncio
@pytest.mark.parametrize("service_class", [llm.LLMService, llm.GeminiLLMService, llm.HybridClinicalLLMService])
async def test_every_long_consultation_chunk_reaches_provider(monkeypatch, service_class):
    chunks = [f"Doctor: Take Med{index} 10 mg daily." for index in range(27)]
    monkeypatch.setattr(llm, "_chunk_clinical_clauses", lambda *args, **kwargs: chunks)
    monkeypatch.setattr(
        llm,
        "filter_clinical_transcript",
        lambda text: {"kept_clause_count": 27, "clinical_focus_lines": chunks, "clinical_transcript": text},
    )
    monkeypatch.setattr(llm, "_merge_and_sanitize_clinical_bundles", lambda **kwargs: kwargs["chunk_bundles"])
    monkeypatch.setattr(llm.settings, "GROQ_API_KEY", "test-groq")
    monkeypatch.setattr(llm.settings, "GEMINI_API_KEY", "test-gemini")
    monkeypatch.setattr(llm.settings, "LLM_PROVIDER_ORDER", "gemini,deterministic")
    calls = []

    async def extract(self, prompt, chunk_index=0):
        calls.append(chunk_index)
        return {"chunk": chunk_index}

    if service_class is llm.HybridClinicalLLMService:
        monkeypatch.setattr(llm.GeminiLLMService, "_try_bundle_chunk", extract)
    else:
        monkeypatch.setattr(service_class, "_try_bundle_chunk", extract)

    result = await service_class().extract_clinical_bundle("Doctor: Take Med0 10 mg daily.")
    assert calls == list(range(27))
    assert len(result) == 27


@pytest.mark.asyncio
async def test_report_checksum_detects_missing_and_modified_pdf():
    service = ReportService(AsyncMock())
    original = b"%PDF-1.4\noriginal report"
    report = SimpleNamespace(pdf_url="reports/test.pdf", checksum=hashlib.sha256(original).hexdigest())
    service.storage = SimpleNamespace(download_file=AsyncMock(return_value=original))

    assert await service.verify_report_checksum(report)
    service.storage.download_file.return_value = b"%PDF-1.4\nmodified report"
    assert not await service.verify_report_checksum(report)
    service.storage.download_file.side_effect = FileNotFoundError()
    assert not await service.verify_report_checksum(report)
