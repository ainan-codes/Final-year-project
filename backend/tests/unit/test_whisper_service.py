"""Unit tests for Open-Source Whisper Speech-to-Text service and device detection."""

from types import SimpleNamespace

import numpy as np
import pytest
import app.services.speech_to_text as stt_module
from app.services.speech_to_text import (
    LANGUAGE_CODES,
    WHISPER_LANGUAGE_MAPPING,
    TranscriptResult,
    OpenSourceWhisperService,
    UnifiedSpeechToTextService,
    detect_device_and_compute_type,
    get_stt_service,
)


class TestDeviceDetection:
    """Test device and quantization detection for laptops and workstations."""

    def test_detect_device_returns_valid_tuple(self):
        device, compute_type = detect_device_and_compute_type()
        assert device in ("cpu", "cuda")
        assert compute_type in ("int8", "float16", "int8_float32", "int8_float16", "default")

    def test_default_laptop_cpu_fallback(self):
        """On machines without CUDA, device should be cpu and compute_type int8."""
        device, compute_type = detect_device_and_compute_type()
        if device == "cpu":
            assert compute_type in ("int8", "int8_float32")


class TestWhisperLanguageMapping:
    """Test language mappings for Indian Indic languages in Whisper."""

    def test_indic_languages_present(self):
        indic_keys = ["en", "hi", "ta", "te", "ml", "kn", "bn", "mr", "gu", "pa"]
        for key in indic_keys:
            assert key in LANGUAGE_CODES
            assert key in WHISPER_LANGUAGE_MAPPING.values()

    def test_locale_to_whisper_code(self):
        assert WHISPER_LANGUAGE_MAPPING["hi-IN"] == "hi"
        assert WHISPER_LANGUAGE_MAPPING["ta-IN"] == "ta"
        assert WHISPER_LANGUAGE_MAPPING["en-IN"] == "en"


class TestTranscriptResult:
    """Test TranscriptResult data structure."""

    def test_transcript_result_serialization(self):
        res = TranscriptResult(
            text="Patient has mild headache and fever.",
            is_final=True,
            confidence=0.98,
            language="hi",
            segments=[
                {"start": 0.0, "end": 2.5, "text": "Patient has mild headache"},
                {"start": 2.5, "end": 4.8, "text": "and fever."},
            ],
            duration_seconds=4.8,
            engine="faster-whisper (open-source)",
            device="cpu [int8]",
        )

        d = res.to_dict()
        assert d["text"] == "Patient has mild headache and fever."
        assert d["confidence"] == 0.98
        assert d["language"] == "hi"
        assert len(d["segments"]) == 2
        assert d["engine"].startswith("faster-whisper")
        assert "cpu" in d["device"]


class TestOpenSourceWhisperService:
    """Test OpenSourceWhisperService instantiation and interfaces."""

    def test_whisper_service_initialization(self):
        service = OpenSourceWhisperService(language="hi", model_size="base")
        assert service.language == "hi"
        assert service.model_size == "base"
        assert service.device in ("cpu", "cuda")

    @pytest.mark.asyncio
    async def test_empty_audio_returns_empty_result(self):
        service = OpenSourceWhisperService(language="en")
        result = await service.transcribe_audio(b"")
        assert result.text == ""
        assert result.is_final is True


class TestUnifiedSTTFallbackChain:
    """Test multi-engine fallback to guarantee zero failures."""

    def test_get_stt_service_returns_unified(self):
        service = get_stt_service("en")
        assert isinstance(service, UnifiedSpeechToTextService)
        assert service.language == "en"

    def test_explicit_offline_quality_uses_local_first(self, monkeypatch):
        from app.core.config import settings

        monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,local")
        service = UnifiedSpeechToTextService("en")
        monkeypatch.setattr(service, "_has_active_groq", lambda: True)
        assert service._resolve_stt_cascade("small")[:2] == ["local", "groq"]
        assert service._resolve_stt_cascade("large-v3-turbo")[:2] == ["groq", "local"]

    @pytest.mark.asyncio
    async def test_unified_service_transcribe_fallback(self):
        service = get_stt_service("en")
        # Transcribe empty or dummy audio - should resolve gracefully without unhandled exception
        result = await service.transcribe_audio(b"")
        assert result is not None
        assert isinstance(result.text, str)


@pytest.mark.parametrize("failure_mode", ["error", "empty"])
@pytest.mark.asyncio
async def test_cloud_failure_and_empty_chunk_resume_locally_without_losing_order(monkeypatch, tmp_path, failure_mode):
    """Completed chunks survive a later provider error, and empty cloud text gets a local retry."""
    monkeypatch.setattr(stt_module, "GROQ_STT_CHUNK_SECONDS", 1)
    monkeypatch.setattr(
        stt_module, "decode_audio_file_to_float32",
        lambda path: (np.ones(3 * 16000, dtype=np.float32) * 0.1, 3.0),
    )
    service = UnifiedSpeechToTextService("en")
    monkeypatch.setattr(service, "_has_active_groq", lambda: True)
    monkeypatch.setattr(service, "_detect_spoken_language_hint", lambda audio, lang: "en")
    cloud_calls = 0
    local_calls = 0

    async def cloud_transcribe(*args, **kwargs):
        nonlocal cloud_calls
        cloud_calls += 1
        if cloud_calls == 2 and failure_mode == "error":
            raise RuntimeError("synthetic rate limit")
        word = "first" if cloud_calls == 1 else ""
        return TranscriptResult(text=word, language="en", engine="groq-whisper", segments=[])

    async def local_transcribe(*args, **kwargs):
        nonlocal local_calls
        local_calls += 1
        return TranscriptResult(text=("second" if local_calls == 1 else "third"), language="en", engine="faster-whisper-base", segments=[])

    service.groq_service = SimpleNamespace(transcribe_audio=cloud_transcribe)
    local_target = SimpleNamespace(transcribe_pcm_array=local_transcribe, device="cpu")
    path = tmp_path / "synthetic.wav"
    path.write_bytes(b"audio-placeholder")
    result = await service._transcribe_audio_file_groq_chunked(path, local_target, language="en")

    assert result is not None
    assert result.text == "first second third"
    assert result.duration_seconds == 3.0
    assert cloud_calls == 2 and local_calls == 2


@pytest.mark.asyncio
async def test_hour_audio_keeps_first_and_last_spoken_chunks(monkeypatch, tmp_path):
    """A 60-minute timeline crosses every upload chunk without truncating the end."""
    audio = np.zeros(3601 * 16000, dtype=np.float32)
    audio[:16000] = 0.1
    audio[-16000:] = 0.1
    monkeypatch.setattr(stt_module, "decode_audio_file_to_float32", lambda path: (audio, 3601.0))
    service = UnifiedSpeechToTextService("en")
    monkeypatch.setattr(service, "_has_active_groq", lambda: True)
    monkeypatch.setattr(service, "_detect_spoken_language_hint", lambda audio, lang: "en")
    calls = 0

    async def cloud_transcribe(*args, **kwargs):
        nonlocal calls
        calls += 1
        word = "beginning" if calls == 1 else "ending"
        offset = 0.0 if calls == 1 else 240.0
        return TranscriptResult(
            text=word, language="en", engine="groq-whisper",
            segments=[{"text": word, "start": offset, "end": offset + 1.0}],
        )

    async def local_transcribe(*args, **kwargs):
        raise AssertionError("Cloud remained available")

    service.groq_service = SimpleNamespace(transcribe_audio=cloud_transcribe)
    local_target = SimpleNamespace(transcribe_pcm_array=local_transcribe, device="cpu")
    path = tmp_path / "hour.wav"
    path.write_bytes(b"audio-placeholder")
    result = await service._transcribe_audio_file_groq_chunked(path, local_target, language="en")

    assert result is not None
    assert result.text == "beginning ending"
    assert result.duration_seconds == 3601.0
    assert calls == 2
    assert result.segments[-1]["start"] == 3600.0


@pytest.mark.asyncio
async def test_mid_upload_groq_failure_switches_to_deepgram_without_losing_chunks(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,deepgram,local")
    monkeypatch.setattr(stt_module, "GROQ_STT_CHUNK_SECONDS", 1)
    monkeypatch.setattr(stt_module, "decode_audio_file_to_float32", lambda path: (np.ones(3 * 16000, dtype=np.float32) * 0.1, 3.0))
    service = UnifiedSpeechToTextService("en")
    monkeypatch.setattr(service, "_has_active_groq", lambda: True)
    monkeypatch.setattr(service, "_detect_spoken_language_hint", lambda audio, lang: "en")
    groq_calls = 0
    deepgram_calls = 0

    async def groq_transcribe(*args, **kwargs):
        nonlocal groq_calls
        groq_calls += 1
        if groq_calls == 2:
            raise RuntimeError("synthetic rate limit")
        return TranscriptResult(text="first", language="en", engine="groq-whisper")

    async def deepgram_transcribe(*args, **kwargs):
        nonlocal deepgram_calls
        deepgram_calls += 1
        word = "second" if deepgram_calls == 1 else "third"
        return TranscriptResult(text=word, language="en", engine="deepgram-nova-3")

    async def local_transcribe(*args, **kwargs):
        raise AssertionError("Deepgram completed the remaining chunks")

    service.groq_service = SimpleNamespace(transcribe_audio=groq_transcribe)
    service.deepgram_service = SimpleNamespace(transcribe_audio=deepgram_transcribe)
    local_target = SimpleNamespace(transcribe_pcm_array=local_transcribe, device="cpu")
    path = tmp_path / "synthetic.wav"
    path.write_bytes(b"placeholder")
    result = await service._transcribe_audio_file_groq_chunked(path, local_target, language="en")

    assert result.text == "first second third"
    assert groq_calls == 2 and deepgram_calls == 2


@pytest.mark.asyncio
async def test_live_commit_groq_failure_switches_to_sarvam(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "STT_PROVIDER_ORDER", "groq,deepgram,sarvam,local")
    service = UnifiedSpeechToTextService("hi")
    monkeypatch.setattr(service, "_has_active_groq", lambda: True)

    async def groq_failure(*args, **kwargs):
        raise RuntimeError("synthetic Groq outage")

    async def sarvam_transcribe(*args, **kwargs):
        return TranscriptResult(text="Patient has fever", language="hi", engine="sarvam-saaras-v4")

    async def unexpected_local(*args, **kwargs):
        raise AssertionError("Sarvam should complete the live commit")

    service.groq_service = SimpleNamespace(transcribe_audio=groq_failure)
    service.deepgram_service = None
    service.sarvam_service = SimpleNamespace(transcribe_audio=sarvam_transcribe)
    service.whisper_service.transcribe_pcm_array = unexpected_local

    result = await service.transcribe_pcm_array(
        np.full(16000, 0.1, dtype=np.float32), language="hi", is_final=True, streaming=False
    )
    assert result.engine == "sarvam-saaras-v4"
    assert result.text == "Patient has fever"
