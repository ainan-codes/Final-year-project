"""
Speech-to-Text service supporting Open-Source Whisper (faster-whisper / CTranslate2),
optional Groq Whisper, and optional Google Cloud Speech.

Engineered for offline/laptop low-latency streaming and file transcription:
- Auto-detects CUDA float16 vs CPU INT8 quantization with multi-thread tuning.
- Resolves locally cached HuggingFace faster-whisper models first (`local_files_only=True`)
  so startup works completely offline with zero network stalls.
- Supports direct Int16 16kHz PCM numpy arrays (zero ffmpeg subprocess overhead per live chunk)
  as well as WAV/WebM/MP3/M4A/OGG container decoding via stdlib `wave`, bundled `PyAV`, or `ffmpeg`.
- RMS energy silence gating avoids decoding silent frames on CPU.
"""

import asyncio
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Optional

import numpy as np

from app.core.config import settings

logger = logging.getLogger(__name__)

# Language code mapping for Indian Indic dialects and international languages
LANGUAGE_CODES = {
    "en": "en-IN",  # English (India)
    "hi": "hi-IN",  # Hindi
    "ta": "ta-IN",  # Tamil
    "te": "te-IN",  # Telugu
    "ml": "ml-IN",  # Malayalam
    "kn": "kn-IN",  # Kannada
    "bn": "bn-IN",  # Bengali
    "mr": "mr-IN",  # Marathi
    "gu": "gu-IN",  # Gujarati
    "pa": "pa-IN",  # Punjabi
    "ur": "ur-IN",  # Urdu
}

WHISPER_LANGUAGE_MAPPING = {
    "en-IN": "en",
    "hi-IN": "hi",
    "ta-IN": "ta",
    "te-IN": "te",
    "ml-IN": "ml",
    "kn-IN": "kn",
    "bn-IN": "bn",
    "mr-IN": "mr",
    "gu-IN": "gu",
    "pa-IN": "pa",
    "ur-IN": "ur",
    "hinglish": "auto",
    "auto": "auto",
}


def resolve_whisper_language(language: Optional[str]) -> Optional[str]:
    """Normalize language code for faster-whisper; return None for auto-detect/code-switched speech."""
    if not language:
        return None
    mapped = WHISPER_LANGUAGE_MAPPING.get(language, language)
    if not mapped or mapped.lower() in {"auto", "hinglish"}:
        return None
    base_code = mapped.split("-")[0].lower()
    if base_code in {"auto", "hinglish"}:
        return None
    return base_code


_HARDWARE_DEVICE_CACHE: Optional[tuple[str, str]] = None


def detect_device_and_compute_type() -> tuple[str, str]:
    """Detect optimal compute device and quantization precision cleanly & quickly."""
    global _HARDWARE_DEVICE_CACHE
    user_device = getattr(settings, "WHISPER_DEVICE", "auto")
    user_compute = getattr(settings, "WHISPER_COMPUTE_TYPE", "auto")

    if user_device != "auto":
        compute = (
            user_compute
            if user_compute != "auto"
            else ("float16" if user_device == "cuda" else "int8")
        )
        return user_device, compute

    if _HARDWARE_DEVICE_CACHE is not None:
        return _HARDWARE_DEVICE_CACHE

    # Probe CTranslate2 directly first (loads in ~50ms vs ~6s for full PyTorch)
    try:
        import ctranslate2

        if hasattr(ctranslate2, "get_cuda_device_count") and ctranslate2.get_cuda_device_count() > 0:
            supported = ctranslate2.get_supported_compute_types("cuda")
            if "float16" in supported or "int8_float16" in supported:
                _HARDWARE_DEVICE_CACHE = ("cuda", "float16")
                return _HARDWARE_DEVICE_CACHE
        else:
            _HARDWARE_DEVICE_CACHE = ("cpu", "int8")
            return _HARDWARE_DEVICE_CACHE
    except Exception:
        pass

    try:
        import torch

        if torch.cuda.is_available():
            _HARDWARE_DEVICE_CACHE = ("cuda", "float16")
            return _HARDWARE_DEVICE_CACHE
    except Exception:
        pass

    _HARDWARE_DEVICE_CACHE = ("cpu", "int8")
    return _HARDWARE_DEVICE_CACHE


def _list_cached_whisper_models() -> list[str]:
    """Return locally cached faster-whisper model names in HuggingFace hub cache."""
    hub_dir = Path.home() / ".cache" / "huggingface" / "hub"
    if not hub_dir.exists():
        return []
    found: list[str] = []
    for entry in hub_dir.iterdir():
        if entry.is_dir() and entry.name.startswith("models--Systran--faster-whisper-"):
            snapshots = entry / "snapshots"
            if snapshots.exists() and any(snapshots.iterdir()):
                found.append(entry.name.replace("models--Systran--faster-whisper-", ""))
    return sorted(found)


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit PCM bytes into a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def pcm16_bytes_to_float32(pcm_bytes: bytes, sample_rate: int = 16000) -> np.ndarray:
    """Convert raw signed 16-bit PCM bytes into mono 16kHz float32 numpy array."""
    if len(pcm_bytes) < 2:
        return np.zeros(0, dtype=np.float32)
    even_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    arr = np.frombuffer(pcm_bytes[:even_len], dtype="<i2").astype(np.float32) / 32768.0
    if sample_rate != 16000 and arr.size > 0:
        new_len = max(1, int(round(arr.size * 16000.0 / float(sample_rate))))
        x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
        arr = np.interp(x_new, x_old, arr).astype(np.float32)
    return arr


def _is_pyav_available() -> bool:
    """Return True when bundled PyAV (`av`) is importable for in-process audio decoding."""
    try:
        import av  # noqa: F401

        return True
    except ImportError:
        return False


def _resolve_cpu_threads() -> int:
    """Resolve optimal intra-op CPU threads (0 in settings = auto up to 8 cores)."""
    configured = int(getattr(settings, "WHISPER_CPU_THREADS", 0) or 0)
    if configured > 0:
        return max(2, configured)
    return min(8, max(2, os.cpu_count() or 4))


def _decode_audio_with_pyav(source: bytes | str | Path) -> Optional[tuple[np.ndarray, float]]:
    """Decode compressed audio bytes or disk files in-process using bundled PyAV (no external ffmpeg binary)."""
    if not source:
        return None
    try:
        import av
    except ImportError:
        return None

    chunks: list[np.ndarray] = []
    open_target: Any = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source)
    try:
        with av.open(open_target) as container:
            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                return None
            resampler = av.audio.resampler.AudioResampler(
                format="fltp",
                layout="mono",
                rate=16000,
            )
            for frame in container.decode(audio_streams[0]):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()
                    if arr.size:
                        chunks.append(arr.reshape(-1).astype(np.float32, copy=False))
            for resampled in resampler.resample(None):
                arr = resampled.to_ndarray()
                if arr.size:
                    chunks.append(arr.reshape(-1).astype(np.float32, copy=False))
    except Exception as exc:
        logger.debug("PyAV audio decode failed: %s", exc)
        return None

    if not chunks:
        return None
    audio_f32 = np.clip(np.concatenate(chunks), -1.0, 1.0).astype(np.float32, copy=False)
    duration = round(float(audio_f32.size) / 16000.0, 3)
    return audio_f32, duration


def decode_audio_file_to_float32(file_path: str | Path) -> tuple[np.ndarray, float]:
    """Stream-decode an audio file from disk (supports 1-hour+ WAV/MP3/M4A/OGG/WebM without duplicate RAM copies)."""
    path = Path(file_path)
    if not path.exists() or path.stat().st_size == 0:
        return np.zeros(0, dtype=np.float32), 0.0

    # Fast path for standard uncompressed RIFF WAV
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(12)
        if len(hdr) >= 12 and hdr[:4] == b"RIFF" and hdr[8:12] == b"WAVE":
            with wave.open(str(path), "rb") as wf:
                nch = wf.getnchannels()
                sr = wf.getframerate()
                sw = wf.getsampwidth()
                if sw == 2 and wf.getnframes() > 0:
                    pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
                    if nch > 1:
                        pcm = pcm.reshape(-1, nch).mean(axis=1)
                    if sr != 16000 and pcm.size > 0:
                        new_len = max(1, int(round(pcm.size * 16000.0 / float(sr))))
                        x_old = np.linspace(0.0, 1.0, num=pcm.size, endpoint=False)
                        x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
                        pcm = np.interp(x_new, x_old, pcm).astype(np.float32)
                    return pcm, round(float(pcm.size) / 16000.0, 3)
    except Exception as exc:
        logger.debug("Fast disk WAV decode failed, falling back to PyAV/ffmpeg: %s", exc)

    decoded = _decode_audio_with_pyav(path)
    if decoded is not None:
        return decoded

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(path),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "f32le",
                "pipe:1",
            ],
            capture_output=True,
            timeout=600,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            arr = np.frombuffer(proc.stdout, dtype="<f4").copy()
            return arr, round(float(arr.size) / 16000.0, 3)

    return np.zeros(0, dtype=np.float32), 0.0


def decode_audio_bytes_to_float32(
    audio_data: bytes,
    assumed_pcm_sample_rate: int = 16000,
    allow_raw_pcm: bool = True,
) -> tuple[np.ndarray, float]:
    """Decode WAV, WebM, OGG, MP3, M4A, or raw PCM16 bytes into mono 16kHz float32."""
    if not audio_data:
        return np.zeros(0, dtype=np.float32), 0.0

    # Fast path 1: Standard RIFF WAV
    if len(audio_data) >= 12 and audio_data[:4] == b"RIFF" and audio_data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(audio_data), "rb") as wf:
                nch = wf.getnchannels()
                sr = wf.getframerate()
                sw = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if sw == 2 and frames:
                arr = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
                if nch > 1:
                    arr = arr.reshape(-1, nch).mean(axis=1)
                if sr != 16000 and arr.size > 0:
                    new_len = max(1, int(round(arr.size * 16000.0 / float(sr))))
                    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
                    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
                    arr = np.interp(x_new, x_old, arr).astype(np.float32)
                return arr, round(float(arr.size) / 16000.0, 3)
            return np.zeros(0, dtype=np.float32), 0.0
        except Exception as exc:
            logger.debug("Fast WAV parse failed, falling back to ffmpeg: %s", exc)

    # Known compressed headers: WebM/Matroska, Ogg, MP3/ID3, MP4/M4A, FLAC
    is_container = (
        audio_data.startswith(b"\x1a\x45\xdf\xa3")
        or audio_data.startswith(b"OggS")
        or audio_data.startswith(b"ID3")
        or audio_data.startswith(b"fLaC")
        or b"ftyp" in audio_data[:16]
        or (len(audio_data) >= 2 and audio_data[0] == 0xFF and (audio_data[1] & 0xE0) == 0xE0)
    )

    if is_container or audio_data.startswith(b"RIFF") or not allow_raw_pcm:
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin is None:
            decoded = _decode_audio_with_pyav(audio_data)
            if decoded is not None:
                return decoded
            return np.zeros(0, dtype=np.float32), 0.0
        if ffmpeg_bin:
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-f",
                    "f32le",
                    "pipe:1",
                ],
                input=audio_data,
                capture_output=True,
                timeout=600,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                arr = np.frombuffer(proc.stdout, dtype="<f4").copy()
                return arr, round(float(arr.size) / 16000.0, 3)
            decoded = _decode_audio_with_pyav(audio_data)
            if decoded is not None:
                return decoded
            logger.warning("ffmpeg decode failed: %s", proc.stderr.decode("utf-8", "ignore")[:200])
            return np.zeros(0, dtype=np.float32), 0.0
        if not allow_raw_pcm:
            return np.zeros(0, dtype=np.float32), 0.0

    # Fallback: treat as raw PCM16 mono
    arr = pcm16_bytes_to_float32(audio_data, sample_rate=assumed_pcm_sample_rate)
    return arr, round(float(arr.size) / 16000.0, 3)


def compute_rms(audio_f32: np.ndarray) -> float:
    """Compute root-mean-square amplitude of normalized float32 waveform."""
    if audio_f32.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio_f32), dtype=np.float64)))


_HALLUCINATION_PHRASES = {
    "thank you for watching",
    "thanks for watching",
    "please like and subscribe",
    "like and subscribe",
    "subscribe to my channel",
    "subscribe",
    "subtitles by",
    "amara.org",
    "transcribed by",
    "silence",
    "applause",
    "[music]",
    "(music)",
    "mbc 뉴스",
}


def has_repetition_loop(text: str) -> bool:
    """Detect degenerate Whisper decoding loops (e.g. '-10-10-10-' or repeated glyphs)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    # Repeated 2-12 char tokens/phrases 4+ consecutive times (e.g. '10-10-10-10', 'ha ha ha ha')
    if re.search(r"(.{2,12}?)\1{3,}", cleaned):
        return True
    # Repeated comma/space-separated words 4+ consecutive times (e.g. 'Doctor, Doctor, Doctor, Doctor')
    if re.search(r"\b([a-zA-Z]{2,20})(?:[\s,;]+\1\b){3,}", cleaned, re.IGNORECASE):
        return True
    # Repeated punctuation/glyph run (e.g. '۔۔۔۔۔۔')
    if re.search(r"([^\w\s])\1{5,}", cleaned):
        return True
    # Repeated Arabic/Indic diacritic or vowel-filler sequence 6+ times
    if re.search(r"([\u0600-\u06FF])\1{5,}", cleaned):
        return True
    return False


def is_whisper_hallucination(text: str) -> bool:
    """Detect common Whisper silence hallucinations or non-lexical symbol noise."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return True
    lowered = cleaned.lower().strip(" .!?,।;:-'\"")
    if not lowered:
        return True
    if lowered in _HALLUCINATION_PHRASES:
        return True
    if any(lowered.startswith(p) for p in ("subtitles by ", "transcribed by ", "thank you for watching")):
        return True
    # Require at least one Unicode word/letter character across all scripts (including Urdu/Telugu/Malayalam)
    if not re.search(r"\w", cleaned, re.UNICODE):
        return True
    return False


def split_speech_utterances(
    audio_f32: np.ndarray,
    sample_rate: int = 16000,
    min_silence_sec: float = 0.28,
    frame_ms: float = 30.0,
    energy_threshold: float = 0.0045,
    min_utterance_sec: float = 0.45,
    max_chunks: int = 8,
) -> list[tuple[float, float, np.ndarray]]:
    """
    Split audio on internal pause boundaries (>= min_silence_sec) for mixed-language turns.

    Running Whisper auto-detection per pause-separated speech burst lets consecutive
    turns (e.g. Hindi -> pause -> Malayalam -> pause -> English) decode in their own
    native language instead of locking one language across the whole buffer.
    """
    total_samples = int(audio_f32.size)
    if total_samples == 0:
        return []
    frame_len = max(160, int(sample_rate * (frame_ms / 1000.0)))
    n_frames = total_samples // frame_len
    if n_frames < 4:
        return [(0.0, round(total_samples / float(sample_rate), 3), audio_f32)]

    trimmed = audio_f32[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(np.square(trimmed), axis=1, dtype=np.float64))
    adaptive_thresh = max(energy_threshold, float(np.max(frame_rms)) * 0.05)
    is_voiced = frame_rms >= adaptive_thresh

    min_silence_frames = max(2, int(round((min_silence_sec * 1000.0) / frame_ms)))
    min_utt_frames = max(2, int(round((min_utterance_sec * 1000.0) / frame_ms)))
    pad_frames = max(1, int(round(90.0 / frame_ms)))

    # Collect raw voiced intervals bridging tiny micro-pauses < min_silence_frames
    raw_spans: list[tuple[int, int]] = []
    in_speech = False
    speech_start = 0
    silence_run = 0

    for idx, voiced in enumerate(is_voiced):
        if voiced:
            if not in_speech:
                in_speech = True
                speech_start = idx
            silence_run = 0
        elif in_speech:
            silence_run += 1
            if silence_run >= min_silence_frames:
                speech_end = idx - silence_run + 1
                if speech_end - speech_start >= min_utt_frames:
                    raw_spans.append((speech_start, speech_end))
                elif raw_spans:
                    prev_s, _ = raw_spans[-1]
                    raw_spans[-1] = (prev_s, speech_end)
                else:
                    raw_spans.append((speech_start, speech_end))
                in_speech = False
                silence_run = 0

    if in_speech:
        speech_end = n_frames - silence_run if silence_run >= min_silence_frames else n_frames
        if speech_end > speech_start:
            raw_spans.append((speech_start, speech_end))

    if len(raw_spans) <= 1:
        return [(0.0, round(total_samples / float(sample_rate), 3), audio_f32)]

    # Cap chunk count cleanly to keep CPU latency fast by merging closest intervals if needed
    while len(raw_spans) > max_chunks:
        best_i = min(range(len(raw_spans) - 1), key=lambda i: raw_spans[i + 1][0] - raw_spans[i][1])
        merged = (raw_spans[best_i][0], raw_spans[best_i + 1][1])
        raw_spans = raw_spans[:best_i] + [merged] + raw_spans[best_i + 2 :]

    chunks: list[tuple[float, float, np.ndarray]] = []
    for s_idx, e_idx in raw_spans:
        start_sample = max(0, (s_idx - pad_frames) * frame_len)
        end_sample = min(total_samples, (e_idx + pad_frames) * frame_len)
        if end_sample - start_sample >= int(sample_rate * 0.25):
            chunks.append(
                (
                    round(start_sample / float(sample_rate), 3),
                    round(end_sample / float(sample_rate), 3),
                    audio_f32[start_sample:end_sample],
                )
            )

    return chunks or [(0.0, round(total_samples / float(sample_rate), 3), audio_f32)]


MEDICAL_HOTWORDS = (
    "Paracetamol, Dolo 650, Crocin, Azithromycin, Amoxicillin, Augmentin, "
    "Pantoprazole, Rabeprazole, Omeprazole, Cetirizine, Levocetirizine, Montelukast, "
    "Ibuprofen, Combiflam, Diclofenac, Metformin, Glimepiride, Amlodipine, "
    "Telmisartan, Atorvastatin, Cefixime, Ciprofloxacin, Ondansetron, Domperidone"
)

_PHONETIC_TERM_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:paracemol|parasetamol|paracitamol|parasitamol|paracetemol|paracetmol|pacetemol|para\s+set\s+a\s+mol\w*|para\s+seem\s+all|para\s+sita\s+mall|paraceta\s+mall)\b", re.I), "Paracetamol"),
    (re.compile(r"\b(?:pantaprazole|pantoprazol|pentoprazole|panto\s+prazole)\b", re.I), "Pantoprazole"),
    (re.compile(r"\b(?:azithromysin|azitromicin|azithro\s+mycin)\b", re.I), "Azithromycin"),
    (re.compile(r"\b(?:amoxycillin|amoxisilin|amoxi\s+cillin)\b", re.I), "Amoxicillin"),
    (re.compile(r"\b(?:augmentine|aug\s+mentin)\b", re.I), "Augmentin"),
    (re.compile(r"\b(?:cetrizine|setirizine|citrizine|cetirizin)\b", re.I), "Cetirizine"),
    (re.compile(r"\b(?:levocetrizine|levo\s+cetirizine)\b", re.I), "Levocetirizine"),
    (re.compile(r"\b(?:montelucast|monti\s+lukast)\b", re.I), "Montelukast"),
    (re.compile(r"\b(?:metformine|met\s+formin)\b", re.I), "Metformin"),
    (re.compile(r"\b(?:telmisarton|telmi\s+sartan)\b", re.I), "Telmisartan"),
    (re.compile(r"\b(?:amlodipin|amlo\s+dipine)\b", re.I), "Amlodipine"),
    (re.compile(r"\b(?:ibuprufen|ibu\s+profen)\b", re.I), "Ibuprofen"),
    (re.compile(r"\b(?:combiflame|combi\s+flam)\b", re.I), "Combiflam"),
    (re.compile(r"\b(?:cefixim|sefixime)\b", re.I), "Cefixime"),
    (re.compile(r"\b(?:ciprofloxasin|cipro\s+floxacin)\b", re.I), "Ciprofloxacin"),
    (re.compile(r"\b(?:domperidon|dom\s+peridone)\b", re.I), "Domperidone"),
    (re.compile(r"\b(?:ondansetrone|ondan\s+setron)\b", re.I), "Ondansetron"),
    (re.compile(r"\b(?:dollo|dolos)\b", re.I), "Dolo"),
    (re.compile(r"\b(tablet|tab\.?|cap\.?|take)\s+dollar\s*(650|500)\b", re.I), r"\1 Dolo \2"),
)


def normalize_clinical_speech_terms(text: str) -> str:
    """Correct common Whisper phonetic slips of clinical medication names cleanly."""
    out = text or ""
    if not out.strip():
        return out
    for pattern, repl in _PHONETIC_TERM_RULES:
        out = pattern.sub(repl, out)
    return out


def _build_hotwords(
    resolved_lang: Optional[str],
    raw_lang: Optional[str] = None,
) -> Optional[str]:
    """Supply medical drug hotwords ONLY in dedicated English mode so auto/Hinglish decoding never loops."""
    raw_norm = (raw_lang or "").strip().lower()
    if resolved_lang == "en" and raw_norm != "hinglish":
        return MEDICAL_HOTWORDS
    return None


def _build_initial_prompt(
    resolved_lang: Optional[str],
    raw_lang: Optional[str] = None,
) -> Optional[str]:
    """Provide domain vocabulary ONLY for English/Hinglish/Hindi modes to keep multi-script auto-detect unbiased."""
    raw_norm = (raw_lang or "").strip().lower()
    if resolved_lang == "en" or raw_norm == "hinglish":
        return (
            "OPD consultation transcript: fever, cough, BP, Tablet Paracetamol, "
            "Dolo 650, Azithromycin, Amoxicillin, Pantoprazole, Cetirizine, Metformin, "
            "mg, twice daily, three times a day, after food."
        )
    if resolved_lang == "hi":
        return "बुखार, खांसी, दर्द, बीपी, पैरासिटामोल 500 एमजी, डोलो 650, दिन में दो बार, खाने के बाद।"
    # Keep mixed/auto (e.g. Hindi + English + Malayalam) and regional modes unbiased during language ID
    return None


class TranscriptResult:
    """Result from speech recognition."""

    def __init__(
        self,
        text: str,
        is_final: bool = False,
        confidence: float = 0.0,
        language: Optional[str] = None,
        segments: Optional[list[dict[str, Any]]] = None,
        duration_seconds: Optional[float] = None,
        engine: str = "faster-whisper",
        device: str = "cpu/int8",
        latency_ms: Optional[int] = None,
        detected_languages: Optional[list[str]] = None,
    ):
        self.text = text
        self.is_final = is_final
        self.confidence = confidence
        self.language = language
        self.segments = segments or []
        self.duration_seconds = duration_seconds
        self.engine = engine
        self.device = device
        self.latency_ms = latency_ms
        if detected_languages is not None:
            self.detected_languages = detected_languages
        elif language and language not in {"auto", "hinglish"}:
            self.detected_languages = [language]
        else:
            self.detected_languages = []

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary."""
        return {
            "text": self.text,
            "is_final": self.is_final,
            "confidence": self.confidence,
            "language": self.language,
            "detected_languages": self.detected_languages,
            "segments": self.segments,
            "duration_seconds": self.duration_seconds,
            "engine": self.engine,
            "device": self.device,
            "latency_ms": self.latency_ms,
        }


class OpenSourceWhisperService:
    """Open-Source Whisper Speech-to-Text Service with local CPU/GPU portability."""

    _model_cache: dict[str, Any] = {}
    _batched_cache: dict[str, Any] = {}

    def __init__(self, language: str = "en", model_size: Optional[str] = None):
        self.language = WHISPER_LANGUAGE_MAPPING.get(language, language or "en")
        self.device, self.compute_type = detect_device_and_compute_type()
        self.cpu_threads = _resolve_cpu_threads()
        requested_model = model_size or getattr(settings, "WHISPER_MODEL", "base")
        if model_size is None and requested_model == "base" and self.device == "cuda":
            requested_model = "small"
        cached = _list_cached_whisper_models()
        # In offline setups, prefer cached model automatically if requested model is missing locally
        if requested_model not in cached and cached and getattr(settings, "WHISPER_LOCAL_ONLY", False):
            requested_model = "base" if "base" in cached else ("small" if "small" in cached else cached[0])
        self.model_size = requested_model

    def is_model_loaded(self) -> bool:
        cache_key = f"{self.model_size}_{self.device}_{self.compute_type}"
        return cache_key in OpenSourceWhisperService._model_cache

    def warmup(self) -> None:
        """Load model, BatchedInferencePipeline, and pre-JIT CTranslate2 buffers with tiny silence pass."""
        engine, model = self._get_model()
        if engine == "faster-whisper" and model is not None:
            self._get_batched_pipeline()
            try:
                list(
                    model.transcribe(
                        np.zeros(3200, dtype=np.float32),
                        vad_filter=False,
                        beam_size=1,
                        condition_on_previous_text=False,
                    )[0]
                )
            except Exception:
                pass

    def _get_batched_pipeline(self) -> Any:
        """Return cached faster-whisper BatchedInferencePipeline for fast multi-minute / 1h audio."""
        cache_key = f"{self.model_size}_{self.device}_{self.compute_type}"
        if cache_key in OpenSourceWhisperService._batched_cache:
            return OpenSourceWhisperService._batched_cache[cache_key]
        engine, model = self._get_model()
        if engine != "faster-whisper" or model is None:
            return None
        try:
            from faster_whisper import BatchedInferencePipeline

            pipeline = BatchedInferencePipeline(model=model)
            OpenSourceWhisperService._batched_cache[cache_key] = pipeline
            return pipeline
        except Exception as exc:
            logger.debug("BatchedInferencePipeline unavailable: %s", exc)
            return None

    def _get_model(self) -> tuple[Optional[str], Any]:
        """Load and cache Whisper model, preferring offline HF cache before network fetch."""
        cache_key = f"{self.model_size}_{self.device}_{self.compute_type}"
        if cache_key in OpenSourceWhisperService._model_cache:
            return OpenSourceWhisperService._model_cache[cache_key]

        try:
            from faster_whisper import WhisperModel

            kwargs: dict[str, Any] = {
                "device": self.device,
                "compute_type": self.compute_type,
            }
            if self.device == "cpu":
                kwargs["cpu_threads"] = self.cpu_threads
                kwargs["num_workers"] = 1

            # Try strictly offline local cache first to avoid slow/failing network calls offline
            try:
                model = WhisperModel(self.model_size, local_files_only=True, **kwargs)
            except Exception:
                if getattr(settings, "WHISPER_LOCAL_ONLY", False):
                    raise
                model = WhisperModel(self.model_size, local_files_only=False, **kwargs)

            OpenSourceWhisperService._model_cache[cache_key] = ("faster-whisper", model)
            logger.info(
                "Loaded faster-whisper model=%s device=%s compute_type=%s threads=%s",
                self.model_size,
                self.device,
                self.compute_type,
                self.cpu_threads,
            )
            return "faster-whisper", model
        except ImportError:
            logger.debug("faster-whisper not installed")
        except Exception as e:
            logger.warning("faster-whisper failed to load: %s", e)

        try:
            import whisper

            model = whisper.load_model(self.model_size, device=self.device)
            OpenSourceWhisperService._model_cache[cache_key] = ("openai-whisper", model)
            return "openai-whisper", model
        except ImportError:
            logger.debug("openai-whisper not installed")
        except Exception as e:
            logger.warning("openai-whisper failed to load: %s", e)

        return None, None

    async def transcribe_pcm_array(
        self,
        audio_f32: np.ndarray,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        is_final: bool = True,
        rms_threshold: float = 0.0035,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Transcribe a normalized mono 16kHz float32 numpy waveform with RMS silence gating & batched long-audio acceleration."""
        started = time.perf_counter()
        raw_lang = language or self.language
        lang = resolve_whisper_language(raw_lang)
        duration = round(float(audio_f32.size) / 16000.0, 3)

        if audio_f32.size < 1600:  # < 100ms
            return TranscriptResult(
                text="",
                is_final=is_final,
                confidence=0.0,
                language=lang or raw_lang or "auto",
                duration_seconds=duration,
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=0,
            )

        rms = compute_rms(audio_f32)
        if rms < rms_threshold:
            return TranscriptResult(
                text="",
                is_final=is_final,
                confidence=0.0,
                language=lang or raw_lang or "auto",
                duration_seconds=duration,
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
            )

        engine, model = self._get_model()
        if engine == "faster-whisper" and model is not None:
            effective_beam = (
                beam_size
                if beam_size is not None
                else (1 if not is_final else getattr(settings, "WHISPER_BEAM_SIZE", 1))
            )
            vad_filter = getattr(settings, "WHISPER_VAD_FILTER", True)
            batched_pipeline = self._get_batched_pipeline() if audio_f32.size >= 16000 * 25 else None

            def _decode_slice(
                chunk_f32: np.ndarray,
                slice_lang_arg: Optional[str],
                time_offset: float,
                report_progress: bool = False,
                use_hints: bool = True,
                override_beam: Optional[int] = None,
                override_temp: Any = 0.0,
            ) -> tuple[list[dict[str, Any]], str, list[str], float]:
                effective_raw = raw_lang if slice_lang_arg is None else slice_lang_arg
                slice_prompt = _build_initial_prompt(slice_lang_arg, effective_raw) if use_hints else None
                slice_hotwords = _build_hotwords(slice_lang_arg, effective_raw) if use_hints else None
                slice_beam = override_beam if override_beam is not None else effective_beam
                use_batched = (
                    batched_pipeline is not None
                    and chunk_f32.size >= 16000 * 25
                    and not isinstance(override_temp, (tuple, list))
                )

                if use_batched:
                    segments_iter, info = batched_pipeline.transcribe(
                        chunk_f32,
                        language=slice_lang_arg,
                        beam_size=slice_beam,
                        initial_prompt=slice_prompt,
                        hotwords=slice_hotwords,
                        batch_size=8 if self.device == "cuda" else 4,
                        chunk_length=30,
                        vad_filter=True,
                        vad_parameters={"min_silence_duration_ms": 400},
                        condition_on_previous_text=False,
                        temperature=override_temp,
                        repetition_penalty=1.05,
                        compression_ratio_threshold=2.4,
                    )
                else:
                    # Skip Silero VAD on short live streaming chunks already proven voiced via RMS
                    effective_vad = False if (not is_final and chunk_f32.size <= 16000 * 10) else vad_filter
                    segments_iter, info = model.transcribe(
                        chunk_f32,
                        language=slice_lang_arg,
                        beam_size=slice_beam,
                        initial_prompt=slice_prompt,
                        hotwords=slice_hotwords,
                        vad_filter=effective_vad,
                        condition_on_previous_text=False,
                        temperature=override_temp,
                        repetition_penalty=1.05,
                        compression_ratio_threshold=2.4,
                    )

                slice_detected = getattr(info, "language", None) or (slice_lang_arg or raw_lang or "auto")
                s_segs: list[dict[str, Any]] = []
                s_parts: list[str] = []
                max_comp = 1.0
                for segment in segments_iter:
                    raw_seg = (segment.text or "").strip()
                    seg_text = normalize_clinical_speech_terms(raw_seg)
                    if not seg_text or is_whisper_hallucination(seg_text):
                        continue
                    no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
                    avg_logprob = float(getattr(segment, "avg_logprob", -0.2) or -0.2)
                    if no_speech_prob > 0.90 and avg_logprob < -1.2:
                        continue
                    comp_ratio = float(getattr(segment, "compression_ratio", 1.0) or 1.0)
                    max_comp = max(max_comp, comp_ratio)
                    s_parts.append(seg_text)
                    conf = round(float(min(1.0, max(0.0, np.exp(avg_logprob)))), 3)
                    s_segs.append(
                        {
                            "text": seg_text,
                            "start": round(time_offset + float(segment.start), 2),
                            "end": round(time_offset + float(segment.end), 2),
                            "confidence": conf,
                            "language": slice_detected,
                        }
                    )
                    if report_progress and progress_callback and duration > 0:
                        progress_callback(min(duration, time_offset + float(segment.end)), duration, seg_text)
                return s_segs, slice_detected, s_parts, max_comp

            def _sync_work() -> tuple[list[dict[str, Any]], str, list[str], list[str]]:
                # In multi-language "auto" mode, split pause-separated turns so each utterance switches language cleanly
                is_auto_mix = lang is None and (raw_lang or "").strip().lower() != "hinglish"
                if is_auto_mix and audio_f32.size >= int(16000 * 1.6):
                    max_utt_chunks = 8 if duration < 45.0 else max(8, min(180, int(duration / 20.0)))
                    utterances = split_speech_utterances(audio_f32, max_chunks=max_utt_chunks)
                    if len(utterances) >= 2:
                        merged_segs: list[dict[str, Any]] = []
                        merged_parts: list[str] = []
                        detected_langs: list[str] = []
                        for u_start, u_end, u_audio in utterances:
                            if compute_rms(u_audio) < rms_threshold:
                                continue
                            u_segs, u_lang, u_parts, _ = _decode_slice(u_audio, None, u_start, report_progress=False)
                            if u_parts:
                                merged_segs.extend(u_segs)
                                merged_parts.extend(u_parts)
                                if u_lang and u_lang not in {"auto", "hinglish"} and u_lang not in detected_langs:
                                    detected_langs.append(u_lang)
                            if progress_callback and duration > 0:
                                progress_callback(min(duration, u_end), duration, " ".join(u_parts))
                        primary = detected_langs[0] if detected_langs else (raw_lang or "auto")
                        return merged_segs, primary, merged_parts, detected_langs

                segs, d_lang, parts, max_comp = _decode_slice(audio_f32, lang, 0.0, report_progress=True)
                joined_text = normalize_clinical_speech_terms(" ".join(parts).strip())

                # Suppress degenerate Whisper loops during live WebSocket chunks immediately (never pollute transcript)
                if not is_final and (has_repetition_loop(joined_text) or max_comp > 2.25):
                    return [], d_lang, [], []

                # Auto-detect & hint-free fallback if initial pass produced a repetition loop or empty mismatch
                if is_final and (
                    has_repetition_loop(joined_text) or max_comp > 2.25 or not parts
                ):
                    auto_segs, auto_lang, auto_parts, auto_comp = _decode_slice(
                        audio_f32,
                        None,
                        0.0,
                        report_progress=True,
                        use_hints=False,
                        override_beam=max(2, effective_beam),
                        override_temp=(0.0, 0.2, 0.4),
                    )
                    auto_joined = normalize_clinical_speech_terms(" ".join(auto_parts).strip())
                    if auto_parts and not has_repetition_loop(auto_joined) and auto_comp <= 2.25:
                        langs = [auto_lang] if auto_lang and auto_lang not in {"auto", "hinglish"} else []
                        return auto_segs, auto_lang, auto_parts, langs
                    if has_repetition_loop(joined_text):
                        return [], d_lang, [], []

                langs = [d_lang] if d_lang and d_lang not in {"auto", "hinglish"} else []
                return segs, d_lang, parts, langs

            loop = asyncio.get_running_loop()
            seg_list, detected_lang, full_parts, detected_langs = await loop.run_in_executor(None, _sync_work)
            avg_conf = (
                round(sum(s["confidence"] for s in seg_list) / len(seg_list), 3) if seg_list else 0.9
            )
            return TranscriptResult(
                text=normalize_clinical_speech_terms(" ".join(full_parts).strip()),
                is_final=is_final,
                confidence=avg_conf,
                language=detected_lang,
                segments=seg_list,
                duration_seconds=duration,
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=int((time.perf_counter() - started) * 1000),
                detected_languages=detected_langs,
            )

        if engine == "openai-whisper" and model is not None:
            def _sync_oai() -> dict[str, Any]:
                return model.transcribe(
                    audio_f32,
                    language=lang if lang and lang != "auto" else None,
                    fp16=(self.device == "cuda"),
                )

            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, _sync_oai)
            seg_list = [
                {
                    "text": (s.get("text") or "").strip(),
                    "start": round(float(s.get("start", 0.0)), 2),
                    "end": round(float(s.get("end", 0.0)), 2),
                    "confidence": 0.85,
                }
                for s in result.get("segments", [])
                if (s.get("text") or "").strip()
            ]
            return TranscriptResult(
                text=(result.get("text") or "").strip(),
                is_final=is_final,
                confidence=0.88,
                language=result.get("language", lang or self.language),
                segments=seg_list,
                duration_seconds=duration,
                engine=f"openai-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )

        return TranscriptResult(
            text="",
            is_final=is_final,
            confidence=0.0,
            language=lang or self.language,
            duration_seconds=duration,
            engine="unavailable",
            device=f"{self.device}/{self.compute_type}",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Transcribe uploaded/buffered audio bytes (WAV, WebM, MP3, M4A, OGG, or PCM16)."""
        if not audio_data:
            return TranscriptResult(
                text="",
                is_final=True,
                confidence=0.0,
                language=language or self.language,
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=0,
            )

        audio_f32, _ = decode_audio_bytes_to_float32(audio_data, allow_raw_pcm=False)
        if audio_f32.size == 0:
            # Retry temp-file decode only for recognized container formats (never random text/binary noise)
            is_known_container = (
                audio_data.startswith(b"RIFF")
                or audio_data.startswith(b"\x1a\x45\xdf\xa3")
                or audio_data.startswith(b"OggS")
                or audio_data.startswith(b"ID3")
                or audio_data.startswith(b"fLaC")
                or b"ftyp" in audio_data[:16]
            )
            if is_known_container:
                engine, model = self._get_model()
                if engine == "faster-whisper" and model is not None:
                    return await self._transcribe_faster_whisper(audio_data, language)
            return TranscriptResult(
                text="",
                is_final=True,
                confidence=0.0,
                language=resolve_whisper_language(language or self.language) or (language or self.language),
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=0,
            )

        return await self.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=True,
            progress_callback=progress_callback,
        )

    async def transcribe_audio_file(
        self,
        file_path: str | Path,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Stream-decode and transcribe a disk audio file (supports 1-hour+ files cleanly)."""
        loop = asyncio.get_running_loop()
        audio_f32, duration = await loop.run_in_executor(None, decode_audio_file_to_float32, file_path)
        if audio_f32.size == 0:
            return TranscriptResult(
                text="",
                is_final=True,
                confidence=0.0,
                language=resolve_whisper_language(language or self.language) or (language or self.language),
                duration_seconds=0.0,
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=0,
            )
        if progress_callback and duration > 0:
            progress_callback(min(duration * 0.05, 5.0), duration, "")
        return await self.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=True,
            progress_callback=progress_callback,
        )

    async def _transcribe_faster_whisper(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
    ) -> TranscriptResult:
        """Temp-file fallback transcription using faster-whisper PyAV."""
        started = time.perf_counter()
        _, model = self._get_model()
        lang = resolve_whisper_language(language or self.language)

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio_data)
            tmp_path = tmp.name

        try:
            loop = asyncio.get_running_loop()

            def _sync_work() -> tuple[list[dict[str, Any]], str, list[str], float]:
                eff_raw = language or self.language
                segments, info = model.transcribe(
                    tmp_path,
                    language=lang,
                    beam_size=getattr(settings, "WHISPER_BEAM_SIZE", 1),
                    initial_prompt=_build_initial_prompt(lang, eff_raw),
                    hotwords=_build_hotwords(lang, eff_raw),
                    vad_filter=getattr(settings, "WHISPER_VAD_FILTER", True),
                    condition_on_previous_text=False,
                    repetition_penalty=1.05,
                    compression_ratio_threshold=2.4,
                )
                detected = getattr(info, "language", None) or (lang or "auto")
                seg_list = []
                parts = []
                for segment in segments:
                    seg_text = normalize_clinical_speech_terms((segment.text or "").strip())
                    if not seg_text or is_whisper_hallucination(seg_text):
                        continue
                    parts.append(seg_text)
                    seg_list.append(
                        {
                            "text": seg_text,
                            "start": round(float(segment.start), 2),
                            "end": round(float(segment.end), 2),
                            "confidence": round(float(min(1.0, max(0.0, np.exp(segment.avg_logprob)))), 3),
                            "language": detected,
                        }
                    )
                return seg_list, detected, parts, float(getattr(info, "duration", 0.0))

            seg_list, detected_lang, parts, dur = await loop.run_in_executor(None, _sync_work)
            avg_conf = (
                round(sum(s["confidence"] for s in seg_list) / len(seg_list), 3) if seg_list else 0.9
            )
            return TranscriptResult(
                text=normalize_clinical_speech_terms(" ".join(parts).strip()),
                is_final=True,
                confidence=avg_conf,
                language=detected_lang,
                segments=seg_list,
                duration_seconds=round(dur, 2),
                engine=f"faster-whisper-{self.model_size}",
                device=f"{self.device}/{self.compute_type}",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as e:
            logger.error("faster-whisper temp-file transcription failed: %s", e)
            return TranscriptResult(
                text="",
                is_final=True,
                confidence=0.0,
                language=lang,
                engine="faster-whisper-error",
                device=f"{self.device}/{self.compute_type}",
            )
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    async def stream_transcribe(
        self,
        audio_stream: AsyncGenerator[bytes, None],
        chunk_duration: float = 2.0,
        language: Optional[str] = None,
    ) -> AsyncGenerator[TranscriptResult, None]:
        """Stream live audio chunks and yield incremental Whisper transcripts."""
        buffer = bytearray()
        target_bytes = max(32000, int(16000 * 2 * chunk_duration))
        lang = language or self.language

        async for chunk in audio_stream:
            buffer.extend(chunk)
            if len(buffer) >= target_bytes:
                pcm_arr = pcm16_bytes_to_float32(bytes(buffer))
                result = await self.transcribe_pcm_array(
                    pcm_arr, language=lang, beam_size=1, is_final=False
                )
                if result.text:
                    yield result
                buffer.clear()

        if buffer:
            pcm_arr = pcm16_bytes_to_float32(bytes(buffer))
            result = await self.transcribe_pcm_array(
                pcm_arr, language=lang, beam_size=1, is_final=True
            )
            if result.text:
                yield result


class GroqWhisperService:
    """Optional cloud Groq Whisper service when GROQ_API_KEY is configured."""

    def __init__(self, language: str = "en"):
        self.language = WHISPER_LANGUAGE_MAPPING.get(language, language)

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
    ) -> TranscriptResult:
        if not settings.GROQ_API_KEY:
            raise ValueError("GROQ_API_KEY not configured")

        from groq import AsyncGroq

        started = time.perf_counter()
        client = AsyncGroq(api_key=settings.GROQ_API_KEY)
        lang = WHISPER_LANGUAGE_MAPPING.get(language or self.language, language or self.language)

        audio_file = io.BytesIO(audio_data)
        audio_file.name = "recording.wav"
        transcription = await client.audio.transcriptions.create(
            file=audio_file,
            model="whisper-large-v3",
            language=lang,
            response_format="verbose_json",
        )

        segments = []
        if hasattr(transcription, "segments") and transcription.segments:
            for seg in transcription.segments:
                segments.append(
                    {
                        "text": seg.get("text", "").strip(),
                        "start": seg.get("start", 0.0),
                        "end": seg.get("end", 0.0),
                        "confidence": 0.95,
                    }
                )

        return TranscriptResult(
            text=getattr(transcription, "text", "").strip(),
            is_final=True,
            confidence=0.95,
            language=getattr(transcription, "language", lang),
            segments=segments,
            duration_seconds=getattr(transcription, "duration", None),
            engine="groq-whisper-large-v3",
            device="cloud",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class GoogleSpeechService:
    """Optional Google Cloud Speech-to-Text service."""

    def __init__(self, language: str = "en"):
        self.language = LANGUAGE_CODES.get(language, language)
        self._client = None

    async def _get_client(self):
        if self._client is None and settings.GOOGLE_APPLICATION_CREDENTIALS:
            from google.cloud import speech

            self._client = speech.SpeechClient()
        return self._client

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
    ) -> TranscriptResult:
        client = await self._get_client()
        if not client:
            raise ValueError("Google Cloud credentials not configured")

        from google.cloud import speech

        started = time.perf_counter()
        lang_code = LANGUAGE_CODES.get(language or self.language, "en-IN")
        audio = speech.RecognitionAudio(content=audio_data)
        config = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=16000,
            language_code=lang_code,
            enable_automatic_punctuation=True,
        )
        response = client.recognize(config=config, audio=audio)
        transcript_parts = []
        confidences = []
        for result in response.results:
            if result.alternatives:
                alt = result.alternatives[0]
                transcript_parts.append(alt.transcript)
                confidences.append(alt.confidence)

        avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
        return TranscriptResult(
            text=" ".join(transcript_parts).strip(),
            is_final=True,
            confidence=round(avg_conf, 3),
            language=lang_code,
            engine="google-cloud-speech",
            device="cloud",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class MockSpeechToTextService:
    """Empty safe stub kept only for backwards imports — never injects fake transcripts."""

    def __init__(self, language: str = "en"):
        self.language = language

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
    ) -> TranscriptResult:
        return TranscriptResult(
            text="",
            is_final=True,
            confidence=0.0,
            language=language or self.language,
            segments=[],
            engine="unavailable",
            device="none",
        )


class UnifiedSpeechToTextService:
    """Unified Speech-to-Text service selecting best available local or cloud backend."""

    def __init__(self, language: str = "en"):
        self.language = language
        self.whisper_service = OpenSourceWhisperService(language)
        # On CPU, stream live partial transcripts using the ultra-fast tiny model (0.33-0.37x RTF)
        # unless a CUDA GPU is active.
        stream_model = (
            getattr(settings, "WHISPER_STREAM_MODEL", "tiny")
            if self.whisper_service.device == "cpu"
            else self.whisper_service.model_size
        )
        self.stream_whisper_service = OpenSourceWhisperService(
            language,
            model_size=stream_model,
        )
        self.groq_service = GroqWhisperService(language) if settings.GROQ_API_KEY else None
        self.google_service = (
            GoogleSpeechService(language) if settings.GOOGLE_APPLICATION_CREDENTIALS else None
        )

    def get_status(self) -> dict[str, Any]:
        """Return honest runtime capabilities for the active machine."""
        cached_models = _list_cached_whisper_models()
        return {
            "stt_engine": f"faster-whisper-{self.whisper_service.model_size}",
            "stt_model": self.whisper_service.model_size,
            "stt_stream_model": self.stream_whisper_service.model_size,
            "cached_models": cached_models,
            "device": self.whisper_service.device,
            "compute_type": self.whisper_service.compute_type,
            "cpu_threads": self.whisper_service.cpu_threads,
            "model_loaded": (
                self.whisper_service.is_model_loaded()
                or self.stream_whisper_service.is_model_loaded()
            ),
            "groq_configured": bool(settings.GROQ_API_KEY),
            "google_speech_configured": bool(settings.GOOGLE_APPLICATION_CREDENTIALS),
            "offline_ready": len(cached_models) > 0,
            "ffmpeg_available": bool(shutil.which("ffmpeg")),
            "pyav_available": _is_pyav_available(),
        }

    async def transcribe_pcm_array(
        self,
        audio_f32: np.ndarray,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        is_final: bool = True,
        streaming: bool = True,
    ) -> TranscriptResult:
        """Fast direct PCM array transcription via local Whisper."""
        target_service = self.stream_whisper_service if streaming else self.whisper_service
        return await target_service.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=is_final,
        )

    def resolve_service(self, model_size: Optional[str] = None) -> OpenSourceWhisperService:
        """Select requested Whisper model tier (tiny/base/small/medium) or configured primary model."""
        allowed_models = {"tiny", "base", "small", "medium", "large-v3"}
        clean_size = (model_size or "").strip().lower()
        if clean_size in allowed_models and clean_size != self.whisper_service.model_size:
            return OpenSourceWhisperService(self.language, model_size=clean_size)
        return self.whisper_service

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
        model_size: Optional[str] = None,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Transcribe audio: try optional Groq Whisper first (<=24MB), else offline batched faster-whisper."""
        if self.groq_service and not getattr(settings, "WHISPER_LOCAL_ONLY", False) and len(audio_data) <= 24 * 1024 * 1024:
            try:
                res = await self.groq_service.transcribe_audio(audio_data, language)
                res.text = normalize_clinical_speech_terms(res.text)
                return res
            except Exception as exc:
                logger.warning("Cloud Groq Whisper failed, using local Whisper: %s", exc)

        target = self.resolve_service(model_size)
        result = await target.transcribe_audio(audio_data, language, progress_callback=progress_callback)
        if result.text or not audio_data:
            return result

        if self.google_service and len(audio_data) <= 10 * 1024 * 1024:
            try:
                return await self.google_service.transcribe_audio(audio_data, language)
            except Exception as exc:
                logger.warning("Google Speech failed: %s", exc)

        return result

    async def transcribe_audio_file(
        self,
        file_path: str | Path,
        language: Optional[str] = None,
        model_size: Optional[str] = None,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Stream-decode and transcribe a disk audio file cleanly (supports 1-hour+ consultations)."""
        path = Path(file_path)
        file_size = path.stat().st_size if path.exists() else 0
        if self.groq_service and not getattr(settings, "WHISPER_LOCAL_ONLY", False) and 0 < file_size <= 24 * 1024 * 1024:
            try:
                res = await self.groq_service.transcribe_audio(path.read_bytes(), language)
                res.text = normalize_clinical_speech_terms(res.text)
                return res
            except Exception as exc:
                logger.warning("Cloud Groq Whisper failed, using local Whisper: %s", exc)

        target = self.resolve_service(model_size)
        return await target.transcribe_audio_file(
            path,
            language=language,
            progress_callback=progress_callback,
        )

    async def stream_transcribe(
        self,
        audio_stream: AsyncGenerator[bytes, None],
        language: Optional[str] = None,
    ) -> AsyncGenerator[TranscriptResult, None]:
        """Stream live audio via Open-Source Whisper."""
        async for result in self.whisper_service.stream_transcribe(
            audio_stream,
            language=language,
        ):
            yield result


def get_stt_service(language: str = "en") -> UnifiedSpeechToTextService:
    """Get unified Speech-to-Text service instance."""
    return UnifiedSpeechToTextService(language)
