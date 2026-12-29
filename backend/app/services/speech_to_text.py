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
    "english": "en",
    "hindi": "hi",
    "tamil": "ta",
    "telugu": "te",
    "malayalam": "ml",
    "kannada": "kn",
    "bengali": "bn",
    "marathi": "mr",
    "gujarati": "gu",
    "punjabi": "pa",
    "urdu": "ur",
    "hinglish": "auto",
    "auto": "auto",
}


def resolve_whisper_language(language: Optional[str]) -> Optional[str]:
    """Normalize language code for faster-whisper; return None for auto-detect/code-switched speech."""
    if not language:
        return None
    clean_in = language.strip()
    mapped = WHISPER_LANGUAGE_MAPPING.get(
        clean_in, WHISPER_LANGUAGE_MAPPING.get(clean_in.lower(), clean_in)
    )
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
                chosen_compute = "float16" if "float16" in supported else "int8_float16"
                _HARDWARE_DEVICE_CACHE = ("cuda", chosen_compute)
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


def _get_total_ram_gb() -> float:
    """Return total physical system RAM in GiB (0.0 if unknown)."""
    try:
        if os.name == "nt":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024.0 ** 3), 2)
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                return round((pages * page_size) / (1024.0 ** 3), 2)
    except Exception:
        pass
    return 0.0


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


def _denoise_audio_float32(audio_f32: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """
    Fast vectorized acoustic cleanup for clinic recordings (removes DC offset, <80Hz fan/AC hum,
    and gently attenuates constant broadband room hiss without distorting clean speech).
    """
    if audio_f32.size < 320:
        return audio_f32
    arr = audio_f32.astype(np.float32, copy=True)
    arr -= float(np.mean(arr, dtype=np.float64))

    # Gentle high-pass taper below 85 Hz (removes 50/60 Hz mains hum, AC rumble, mic thumps)
    if arr.size >= 512:
        spec = np.fft.rfft(arr)
        freqs = np.fft.rfftfreq(arr.size, d=1.0 / float(sample_rate))
        hum_mask = freqs < 85.0
        if np.any(hum_mask):
            gain = np.ones_like(freqs, dtype=np.float32)
            gain[freqs < 55.0] = 0.05
            trans = (freqs >= 55.0) & (freqs < 85.0)
            gain[trans] = 0.05 + 0.95 * ((freqs[trans] - 55.0) / 30.0)
            spec *= gain
            arr = np.fft.irfft(spec, n=arr.size).astype(np.float32, copy=False)

    # Adaptive stationary noise-floor attenuation (only when steady background noise is audible)
    frame_len = max(160, int(sample_rate * 0.02))
    n_frames = arr.size // frame_len
    if n_frames >= 10:
        view = arr[: n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(np.square(view), axis=1, dtype=np.float64))
        noise_floor = float(np.percentile(frame_rms, 15))
        speech_peak = float(np.percentile(frame_rms, 95))
        if noise_floor > 0.0045 and speech_peak > noise_floor * 3.5:
            quiet_frames = frame_rms < (noise_floor * 1.25)
            view[quiet_frames] *= 0.35

    return np.clip(arr, -1.0, 1.0).astype(np.float32, copy=False)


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
    # Repeated non-digit character loop (e.g. Tibetan 'ༀༀༀ...' or Arabic/Indic vowel spam)
    if re.search(r"([^\d\s])\1{6,}", cleaned):
        return True
    # Repeated Arabic/Indic diacritic or vowel-filler sequence 6+ times
    if re.search(r"([\u0600-\u06FF])\1{5,}", cleaned):
        return True
    return False


_SCRIPT_RANGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ml", re.compile(r"[\u0D00-\u0D7F]")),
    ("ta", re.compile(r"[\u0B80-\u0BFF]")),
    ("te", re.compile(r"[\u0C00-\u0C7F]")),
    ("bn", re.compile(r"[\u0980-\u09FF]")),
    ("gu", re.compile(r"[\u0A80-\u0AFF]")),
    ("kn", re.compile(r"[\u0C80-\u0CFF]")),
    ("pa", re.compile(r"[\u0A00-\u0A7F]")),
    ("hi", re.compile(r"[\u0900-\u097F]")),
    ("ar_script", re.compile(r"[\u0600-\u06FF]")),
)

_MANGLISH_CUE_RE = re.compile(
    r"\b(?:pani|panim|chuma|chumayem|thalavedana|thondavedana|divasam|divasamaai|"
    r"gulika\w*|gullig\w*|neram|shesham|vishramam|rogikku|roge|munu|moonu|randu|karikyu\w*|karikug\w*|kazhikk\w*)\b",
    re.IGNORECASE,
)

_HINGLISH_CUE_RE = re.compile(
    r"\b(?:bukhar|bhukhar|bhukhaar|bookhar|khansi|khaasi|khancei|khanse|dard|dins|dinme|dinse|dintak|"
    r"takle|khane|khani|baad|subah|shaam|goli|mariz|mareez|sahab|saab|mujhe|din)\b",
    re.IGNORECASE,
)

_ENGLISH_CLINICAL_CUE_RE = re.compile(
    r"\b(?:patient|fever|cough|headache|sore|throat|degrees|prescribed|tablet|capsule|"
    r"twice|thrice|daily|after|before|food|come|back|days|bp|pulse|temperature|spo2|"
    r"drink|water|warm|pain|complains|stomach|acidity|take|over|morning|night|doctor)\b",
    re.IGNORECASE,
)


def _infer_segment_language(text: str, fallback_lang: Optional[str]) -> str:
    """Infer accurate per-segment language from Unicode script and clinical lexical cues."""
    clean = (text or "").strip()
    fb = fallback_lang if fallback_lang and fallback_lang not in {"auto", "hinglish"} else "auto"
    if not clean:
        return fb

    for code, pat in _SCRIPT_RANGES:
        if pat.search(clean):
            if code == "hi" and fb == "mr":
                return "mr"
            if code == "ar_script":
                return "ur" if fb == "ur" else "hi"
            return code

    if _MANGLISH_CUE_RE.search(clean):
        return "ml"
    if _HINGLISH_CUE_RE.search(clean):
        return "hi"
    en_hits = len(_ENGLISH_CLINICAL_CUE_RE.findall(clean))
    if en_hits >= 2 or (en_hits >= 1 and fb in {"hi", "ur", "si", "auto"}):
        return "en"
    return fb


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
    "Paracetamol, Dolo 650, Crocin, Calpol, Azithromycin, Amoxicillin, Augmentin, "
    "Pantoprazole, Pan 40, Pan D, Rabeprazole, Omeprazole, Cetirizine, Levocetirizine, "
    "Montelukast, Ibuprofen, Combiflam, Diclofenac, Aceclofenac, Zerodol, Metformin, "
    "Glimepiride, Amlodipine, Telmisartan, Atorvastatin, Cefixime, Ciprofloxacin, "
    "Ofloxacin, Ondansetron, Domperidone, Salbutamol, Ascoril, Benadryl, Sinarest, BP 120/80"
)

def _repair_spoken_bp_match(m: re.Match[str]) -> str:
    """Format the spoken pair without changing either value."""
    return f"{m.group(1)} {m.group(2)}{m.group(3)}/{m.group(4)}"


_PHONETIC_TERM_RULES: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"\b(?:parasyetomol|paracemol|parasetamol|parasettamol|paracitamol|parasitamol|paracetemol|paracetmol|pacetemol|paracetamole|para\s+set\s+a\s+mol\w*|para\s+set\s*a\s*mol|para\s+settamol|para\s+setamol|para\s+citamol|para\s+seem\s+all|para\s+sita\s+mall|paraceta\s+mall|per\s+se\s+to\s+mall|para\s+si\s+tumal|fyara\s+si\s+tumal)\b", re.I), "Paracetamol"),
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
    (re.compile(r"\b(?:salbutamole|salbuta\s+mol)\b", re.I), "Salbutamol"),
    (re.compile(r"\b(?:glimeperide|glimi\s+piride)\b", re.I), "Glimepiride"),
    (re.compile(r"\b(?:dollo|dolos|doulo)\b", re.I), "Dolo"),
    (re.compile(r"\b(tablet|tab\.?|cap\.?|take)[,\s]+(?:\$?\s*2\.?\s*|\$|dollar\s+)(650|500)\b", re.I), r"\1 Dolo \2"),
    (re.compile(r"\bpation\s+(has|complains|is|with)\b", re.I), r"Patient \1"),
    (re.compile(r"\bso\s+throat\b", re.I), "sore throat"),
    (re.compile(r"\bwise\s+da[iy]ly\b", re.I), "twice daily"),
    (re.compile(r"\bwise\s+(after|before|with|for)\b", re.I), r"twice \1"),
    (re.compile(r"(?:\b|\s)(?:ملگرانز|ملگرام|ملی\s*گرام|ملیگرام)"), " mg"),
    (re.compile(r"(\d+)\s*مجھ(?:\b|\s)"), r"\1 mg "),
    (
        re.compile(
            r"\b(bp|b\.p\.?|blood\s*pressure|pressure)\s*((?:is|was|about|around|of|at|:)?\s*)(\d{2,3})\s+(?:bar|ba+r)\s+(1[5-9]|[4-9]\d|1[0-5]\d)\b",
            re.I,
        ),
        _repair_spoken_bp_match,
    ),
)


def normalize_clinical_speech_terms(text: str) -> str:
    """Correct common Whisper phonetic slips of clinical medication names and vitals cleanly."""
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
    """Provide neutral context for single-language modes without biasing mixed-script decoding."""
    raw_norm = (raw_lang or "").strip().lower()
    if raw_norm == "hinglish":
        return None
    if resolved_lang == "en":
        return "Doctor and patient consultation. Transcribe the words that were spoken."
    if resolved_lang == "hi":
        return "डॉक्टर और मरीज़ की बातचीत।"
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
        total_ram_gb = _get_total_ram_gb()
        cached = _list_cached_whisper_models()
        auto_upgrade = bool(getattr(settings, "WHISPER_AUTO_UPGRADE", True))

        requested_model = model_size or getattr(settings, "WHISPER_MODEL", "large-v3")
        if requested_model in {"large", "large-v3-turbo", "whisper-large-v3-turbo", "turbo"}:
            requested_model = "large-v3"

        if model_size is None and auto_upgrade:
            if requested_model == "large-v3":
                # Use local large-v3 on CUDA GPUs, >=11GB RAM high-spec laptops, high-core CPUs (unknown RAM), or when cached.
                # Auto-step down on <=8GB CPU-only machines so local inference stays responsive.
                high_spec_cpu = self.device == "cpu" and (
                    total_ram_gb >= 11.0 or (total_ram_gb == 0.0 and self.cpu_threads >= 8)
                )
                if self.device != "cuda" and not high_spec_cpu and "large-v3" not in cached:
                    requested_model = (
                        "small"
                        if ("small" in cached or self.cpu_threads >= 6)
                        else ("base" if "base" in cached else "small")
                    )
            elif requested_model == "base":
                if self.device == "cuda" or (total_ram_gb >= 11.0 and self.cpu_threads >= 8):
                    requested_model = "large-v3"
                elif self.cpu_threads >= 8:
                    requested_model = "small"

        # In offline-only mode, use the highest-tier model actually cached locally if target isn't present
        if requested_model not in cached and cached and getattr(settings, "WHISPER_LOCAL_ONLY", False):
            for cand in ("large-v3", "medium", "small", "base", "tiny"):
                if cand in cached and (self.device == "cuda" or cand != "medium" or "small" not in cached):
                    requested_model = cand
                    break
            else:
                requested_model = cached[0]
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
            batched_threshold_secs = 25 if self.device == "cuda" else 45
            batched_pipeline = (
                self._get_batched_pipeline()
                if audio_f32.size >= 16000 * batched_threshold_secs
                else None
            )

            def _recover_arabic_hi_segment(seg_audio: np.ndarray) -> Optional[str]:
                """Re-decode a Hindi segment that slipped into Urdu/Arabic script using a Devanagari anchor."""
                if seg_audio.size < 4800:
                    return None
                re_segs, _ = model.transcribe(
                    seg_audio,
                    language="hi",
                    beam_size=1,
                    initial_prompt=_build_initial_prompt("hi", "hi"),
                    vad_filter=False,
                    condition_on_previous_text=False,
                    temperature=0.0,
                    repetition_penalty=1.05,
                    compression_ratio_threshold=2.4,
                )
                re_parts: list[str] = []
                for rs in re_segs:
                    rt = normalize_clinical_speech_terms((rs.text or "").strip())
                    if rt and not is_whisper_hallucination(rt):
                        re_parts.append(rt)
                candidate = " ".join(re_parts).strip()
                if not candidate or has_repetition_loop(candidate):
                    return None
                if not re.search(r"[\u0600-\u06FF]", candidate) and re.search(r"[\u0900-\u097Fa-zA-Z]", candidate):
                    return candidate
                return None

            def _decode_slice(
                chunk_f32: np.ndarray,
                slice_lang_arg: Optional[str],
                time_offset: float,
                report_progress: bool = False,
                use_hints: bool = True,
                override_beam: Optional[int] = None,
                override_temp: Any = 0.0,
                allow_hi_script_recovery: bool = True,
            ) -> tuple[list[dict[str, Any]], str, list[str], float]:
                chunk_f32 = _denoise_audio_float32(chunk_f32)
                effective_raw = raw_lang if slice_lang_arg is None else slice_lang_arg
                slice_prompt = _build_initial_prompt(slice_lang_arg, effective_raw) if use_hints else None
                slice_hotwords = _build_hotwords(slice_lang_arg, effective_raw) if use_hints else None
                slice_beam = override_beam if override_beam is not None else effective_beam
                use_multilingual = slice_lang_arg is None
                use_batched = (
                    batched_pipeline is not None
                    and chunk_f32.size >= 16000 * batched_threshold_secs
                    and not isinstance(override_temp, (tuple, list))
                )

                if use_batched:
                    segments_iter, info = batched_pipeline.transcribe(
                        chunk_f32,
                        language=slice_lang_arg,
                        multilingual=use_multilingual,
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
                    transcribe_kwargs: dict[str, Any] = {
                        "language": slice_lang_arg,
                        "multilingual": use_multilingual,
                        "beam_size": slice_beam,
                        "initial_prompt": slice_prompt,
                        "hotwords": slice_hotwords,
                        "vad_filter": effective_vad,
                        "condition_on_previous_text": False,
                        "temperature": override_temp,
                        "repetition_penalty": 1.05,
                        "compression_ratio_threshold": 2.4,
                    }
                    if effective_vad:
                        transcribe_kwargs["vad_parameters"] = {"min_silence_duration_ms": 400}
                    segments_iter, info = model.transcribe(chunk_f32, **transcribe_kwargs)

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

                    ar_chars = len(re.findall(r"[\u0600-\u06FF]", seg_text))
                    latin_chars = len(re.findall(r"[A-Za-z]", seg_text))
                    if (
                        allow_hi_script_recovery
                        and is_final
                        and slice_detected == "hi"
                        and (raw_lang or "").strip().lower() != "ur"
                        and ar_chars >= 6
                        and latin_chars < ar_chars
                        and not has_repetition_loop(seg_text)
                    ):
                        s_i = max(0, int((float(segment.start) - 0.15) * 16000))
                        e_i = min(chunk_f32.size, int((float(segment.end) + 0.15) * 16000))
                        recovered = _recover_arabic_hi_segment(chunk_f32[s_i:e_i])
                        if recovered:
                            seg_text = recovered

                    seg_lang = (
                        _infer_segment_language(seg_text, slice_detected)
                        if slice_lang_arg is None
                        else slice_detected
                    )
                    s_parts.append(seg_text)
                    conf = round(float(min(1.0, max(0.0, np.exp(avg_logprob)))), 3)
                    s_segs.append(
                        {
                            "text": seg_text,
                            "start": round(time_offset + float(segment.start), 2),
                            "end": round(time_offset + float(segment.end), 2),
                            "confidence": conf,
                            "language": seg_lang,
                        }
                    )
                    if report_progress and progress_callback and duration > 0:
                        progress_callback(min(duration, time_offset + float(segment.end)), duration, seg_text)
                return s_segs, slice_detected, s_parts, max_comp

            def _decode_with_recovery(
                chunk_f32: np.ndarray,
                slice_lang_arg: Optional[str],
                time_offset: float,
                report_progress: bool = False,
                allow_turn_split: bool = True,
            ) -> tuple[list[dict[str, Any]], str, list[str]]:
                segs, d_lang, parts, max_comp = _decode_slice(
                    chunk_f32, slice_lang_arg, time_offset, report_progress=report_progress
                )
                joined_text = normalize_clinical_speech_terms(" ".join(parts).strip())
                seg_looped = any(has_repetition_loop(s.get("text", "")) for s in segs)

                # Suppress degenerate Whisper loops during live WebSocket chunks immediately (never pollute transcript)
                if not is_final and (has_repetition_loop(joined_text) or seg_looped or max_comp > 2.25):
                    clean_segs = [s for s in segs if not has_repetition_loop(s.get("text", ""))]
                    if clean_segs and max_comp <= 2.25:
                        return clean_segs, d_lang, [s["text"] for s in clean_segs]
                    return [], d_lang, []

                # Auto-detect & hint-free fallback if initial pass produced a repetition loop or empty speech on energetic audio
                chunk_dur = float(chunk_f32.size) / 16000.0
                chunk_rms = compute_rms(chunk_f32)
                should_retry_empty = (not parts) and chunk_dur >= 2.0 and chunk_rms >= 0.015
                if is_final and (has_repetition_loop(joined_text) or seg_looped or max_comp > 2.25 or should_retry_empty):
                    # When mixed/stitched multi-language turns cause a loop on one long clip, split on pauses first
                    if (
                        allow_turn_split
                        and slice_lang_arg is None
                        and (has_repetition_loop(joined_text) or seg_looped)
                        and chunk_dur >= 3.0
                    ):
                        turn_utts = split_speech_utterances(
                            chunk_f32,
                            min_silence_sec=0.35,
                            min_utterance_sec=1.2,
                            max_chunks=6,
                        )
                        if len(turn_utts) >= 2:
                            t_segs: list[dict[str, Any]] = []
                            t_parts: list[str] = []
                            for u_start, _, u_audio in turn_utts:
                                if compute_rms(u_audio) < rms_threshold:
                                    continue
                                us, _, up = _decode_with_recovery(
                                    u_audio,
                                    None,
                                    time_offset + u_start,
                                    report_progress=False,
                                    allow_turn_split=False,
                                )
                                if up:
                                    t_segs.extend(us)
                                    t_parts.extend(up)
                            t_joined = normalize_clinical_speech_terms(" ".join(t_parts).strip())
                            if t_parts and not has_repetition_loop(t_joined):
                                t_primary = (t_segs[0].get("language") if t_segs else None) or d_lang
                                return t_segs, t_primary, t_parts

                    retry_beam = max(2, effective_beam) if self.model_size == "tiny" else effective_beam
                    retry_temp: Any = (0.0, 0.2) if (self.device == "cuda" or self.model_size == "tiny") else 0.0
                    auto_segs, auto_lang, auto_parts, auto_comp = _decode_slice(
                        chunk_f32,
                        None,
                        time_offset,
                        report_progress=report_progress,
                        use_hints=False,
                        override_beam=retry_beam,
                        override_temp=retry_temp,
                    )
                    auto_joined = normalize_clinical_speech_terms(" ".join(auto_parts).strip())
                    if auto_parts and not has_repetition_loop(auto_joined) and auto_comp <= 2.25:
                        return auto_segs, auto_lang, auto_parts

                    if d_lang == "ml" or auto_lang == "ml":
                        ml_segs, _, ml_parts, ml_comp = _decode_slice(
                            chunk_f32,
                            "en",
                            time_offset,
                            report_progress=report_progress,
                            use_hints=False,
                            override_beam=max(2, effective_beam),
                            override_temp=0.0 if self.device == "cpu" else (0.0, 0.2, 0.4),
                            allow_hi_script_recovery=False,
                        )
                        ml_joined = normalize_clinical_speech_terms(" ".join(ml_parts).strip())
                        if ml_parts and not has_repetition_loop(ml_joined) and ml_comp <= 2.25:
                            for seg in ml_segs:
                                seg["language"] = "ml"
                            return ml_segs, "ml", ml_parts

                    if has_repetition_loop(joined_text) or seg_looped:
                        clean_segs = [s for s in segs if not has_repetition_loop(s.get("text", ""))]
                        if clean_segs:
                            return clean_segs, d_lang, [s["text"] for s in clean_segs]
                        return [], d_lang, []

                return segs, d_lang, parts

            def _collect_detected_langs(segs: list[dict[str, Any]], primary: Optional[str]) -> list[str]:
                seen: list[str] = []
                for s in segs:
                    sl = s.get("language")
                    if sl and sl not in {"auto", "hinglish"} and sl not in seen:
                        seen.append(sl)
                if not seen and primary and primary not in {"auto", "hinglish"}:
                    seen.append(primary)
                return seen

            def _run_utterance_split(silence_sec: float, min_utt_sec: float, max_c: int) -> Optional[tuple[list[dict[str, Any]], str, list[str], list[str]]]:
                utterances = split_speech_utterances(
                    audio_f32,
                    min_silence_sec=silence_sec,
                    min_utterance_sec=min_utt_sec,
                    max_chunks=max_c,
                )
                if len(utterances) < 2:
                    return None
                merged_segs: list[dict[str, Any]] = []
                merged_parts: list[str] = []
                for u_start, u_end, u_audio in utterances:
                    if compute_rms(u_audio) < rms_threshold:
                        continue
                    u_segs, _u_lang, u_parts = _decode_with_recovery(
                        u_audio, None, u_start, report_progress=False
                    )
                    if u_parts:
                        merged_segs.extend(u_segs)
                        merged_parts.extend(u_parts)
                    if progress_callback and duration > 0:
                        progress_callback(min(duration, u_end), duration, " ".join(u_parts))
                if merged_parts:
                    detected_langs = _collect_detected_langs(merged_segs, None)
                    primary = detected_langs[0] if detected_langs else (raw_lang or "auto")
                    return merged_segs, primary, merged_parts, detected_langs
                return None

            def _sync_work() -> tuple[list[dict[str, Any]], str, list[str], list[str]]:
                # In multi-language "auto" mode on long multi-turn audio (>=45s), split on true turn pauses (>=0.65s);
                # clips <45s run 1-shot multilingual=True first and split per pause-turn if 1-shot drops speech.
                is_auto_mix = lang is None and (raw_lang or "").strip().lower() != "hinglish"
                if is_auto_mix and is_final and duration >= 45.0:
                    split_res = _run_utterance_split(0.65, 1.8, max(4, min(60, int(duration / 30.0))))
                    if split_res is not None:
                        return split_res

                effective_decode_lang = lang
                if is_final and lang and duration >= 1.8 and self.model_size != "tiny" and hasattr(model, "detect_language"):
                    try:
                        det_lang, det_prob, _ = model.detect_language(_denoise_audio_float32(audio_f32[: 16000 * 15]))
                        if (
                            det_lang
                            and det_lang != lang
                            and not (lang == "hi" and det_lang == "ur")
                            and float(det_prob or 0.0) >= 0.78
                        ):
                            effective_decode_lang = det_lang
                    except Exception:
                        pass

                segs, d_lang, parts = _decode_with_recovery(
                    audio_f32, effective_decode_lang, 0.0, report_progress=True
                )
                if is_auto_mix and is_final and (not parts or has_repetition_loop(" ".join(parts))):
                    split_res = _run_utterance_split(0.42, 1.5, 8)
                    if split_res is not None:
                        return split_res
                detected_langs = _collect_detected_langs(segs, d_lang)
                # A short consultation can switch languages across pauses even when
                # the one-shot decoder labels every segment with its first language.
                # Decode clear turns independently and keep the split result only
                # when it actually recovers more than one language and the words.
                if is_auto_mix and is_final and 15.0 <= duration < 45.0 and len(detected_langs) < 2:
                    split_res = _run_utterance_split(0.42, 1.5, 8)
                    if split_res is not None:
                        split_segs, split_primary, split_parts, split_langs = split_res
                        if len(split_langs) >= 2 and len(" ".join(split_parts)) >= len(" ".join(parts)) * 0.7:
                            return split_segs, split_primary, split_parts, split_langs
                primary = detected_langs[0] if detected_langs and effective_decode_lang is None else d_lang
                return segs, primary, parts, detected_langs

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

        audio_f32, duration = decode_audio_bytes_to_float32(audio_data, allow_raw_pcm=False)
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

        res = await self.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=True,
            progress_callback=progress_callback,
        )
        if progress_callback and duration > 0:
            progress_callback(round(duration, 2), round(duration, 2), "")
        return res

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
        res = await self.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=True,
            progress_callback=progress_callback,
        )
        if progress_callback and duration > 0:
            progress_callback(round(duration, 2), round(duration, 2), "")
        return res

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


_UNAVAILABLE_GROQ_STT_KEYS: set[str] = set()
GROQ_STT_CHUNK_SECONDS = 480
_CLOUD_MODEL_ALIASES = {"large-v3-turbo", "whisper-large-v3-turbo", "turbo", "cloud"}


class GroqWhisperService:
    """Optional cloud Groq Whisper service when GROQ_API_KEY is configured."""

    GROQ_AUDIO_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    _TRANSLITERATED_EN_IN_HI_RE = re.compile(
        r"(?:पेश[ंन]्ट|फीवर|टेंपरेचर|डिग्री[जज़]?|प्रिस्क्राइब|थ्रोट|ट्वाइस|आफ्टर\s*फूड|ड्रिंक\s*वार्म\s*वाटर|थ्री\s*डे[जज़])"
    )
    _CORE_HI_CLINICAL_RE = re.compile(
        r"(?:बुखार|खांसी|खाँसी|दर्द|जुकाम|सुबह|दोपहर|शाम|कमजोरी|चक्कर|मरीज|रोगी|उल्टी|दस्त)"
    )

    def __init__(self, language: str = "en"):
        self.language = WHISPER_LANGUAGE_MAPPING.get(language, language)

    async def _post_groq_transcription(
        self,
        audio_data: bytes,
        chosen_model: str,
        lang: Optional[str],
        raw_lang: str,
    ) -> dict[str, Any]:
        keys = [k for k in settings.groq_api_keys_list if k not in _UNAVAILABLE_GROQ_STT_KEYS]
        if not keys:
            raise ValueError("GROQ_API_KEY not configured or credits exhausted")

        import httpx

        form_data: dict[str, str] = {
            "model": chosen_model,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if lang:
            form_data["language"] = lang
        prompt_hint = _build_initial_prompt(lang, raw_lang)
        if prompt_hint:
            form_data["prompt"] = prompt_hint

        last_err = "Groq Whisper request failed"
        async with httpx.AsyncClient(timeout=60.0) as client:
            for api_key in keys:
                resp = await client.post(
                    self.GROQ_AUDIO_URL,
                    headers={"Authorization": f"Bearer {api_key}"},
                    files={"file": ("recording.wav", audio_data, "audio/wav")},
                    data=form_data,
                )
                if resp.status_code == 200:
                    return resp.json()
                err_txt = (resp.text or "")[:250]
                last_err = f"Groq Whisper HTTP {resp.status_code}: {err_txt}"
                err_low = err_txt.lower()
                if resp.status_code in {401, 402, 403} or (
                    resp.status_code == 429
                    and any(tok in err_low for tok in ("insufficient_quota", "credit", "billing", "expired"))
                ):
                    _UNAVAILABLE_GROQ_STT_KEYS.add(api_key)
                    logger.warning("Groq Whisper key unavailable/exhausted (%s); failing over", last_err)
                    continue
                if resp.status_code in {429, 500, 502, 503}:
                    logger.warning("Groq Whisper key/attempt failed (%s); rotating if backup key available", last_err)
                    continue
                raise RuntimeError(last_err)
        raise RuntimeError(last_err)

    async def transcribe_audio(
        self,
        audio_data: bytes,
        language: Optional[str] = None,
        model_size: Optional[str] = None,
    ) -> TranscriptResult:
        if not settings.groq_api_keys_list:
            raise ValueError("GROQ_API_KEY not configured")

        started = time.perf_counter()
        raw_lang = (language or self.language or "").strip().lower()
        lang = resolve_whisper_language(raw_lang)
        # Preserve readable code-switched English/Hinglish medication spelling via whisper-large-v3-turbo
        default_model = getattr(settings, "GROQ_WHISPER_MODEL", "whisper-large-v3") or "whisper-large-v3"
        req_model = (model_size or "").strip().lower()
        if req_model in {"large-v3-turbo", "whisper-large-v3-turbo", "turbo"}:
            chosen_model = "whisper-large-v3-turbo"
        elif req_model == "large-v3":
            chosen_model = "whisper-large-v3"
        else:
            chosen_model = "whisper-large-v3-turbo" if raw_lang in {"hinglish", "auto", ""} else default_model

        transcription = await self._post_groq_transcription(audio_data, chosen_model, lang, raw_lang)
        raw_preview = str(transcription.get("text") or "")
        # Rescue English speech accidentally uploaded under Hindi UI selector (avoids phonetic Devanagari)
        if (
            lang == "hi"
            and raw_preview
            and self._TRANSLITERATED_EN_IN_HI_RE.search(raw_preview)
            and not self._CORE_HI_CLINICAL_RE.search(raw_preview)
        ):
            try:
                auto_tr = await self._post_groq_transcription(audio_data, chosen_model, None, "auto")
                auto_txt = str(auto_tr.get("text") or "").strip()
                if auto_txt and len(auto_txt) >= 5:
                    transcription = auto_tr
                    lang = resolve_whisper_language(auto_tr.get("language")) or "en"
            except Exception as exc:
                logger.debug("Auto-language rescue skipped: %s", exc)

        raw_detected = transcription.get("language") or lang or "auto"
        detected_lang = resolve_whisper_language(raw_detected) or raw_detected

        segments = []
        seg_texts: list[str] = []
        for seg in transcription.get("segments") or []:
            raw_seg = str(seg.get("text") or "").strip()
            clean_seg = normalize_clinical_speech_terms(raw_seg)
            if not clean_seg or is_whisper_hallucination(clean_seg) or has_repetition_loop(clean_seg):
                continue
            seg_lang = _infer_segment_language(clean_seg, detected_lang)
            seg_texts.append(clean_seg)
            segments.append(
                {
                    "text": clean_seg,
                    "start": float(seg.get("start", 0.0)),
                    "end": float(seg.get("end", 0.0)),
                    "confidence": 0.95,
                    "language": seg_lang,
                }
            )

        full_text = normalize_clinical_speech_terms(
            (" ".join(seg_texts) if seg_texts else str(transcription.get("text") or "")).strip()
        )
        if is_whisper_hallucination(full_text):
            full_text = ""

        detected_langs = []
        for s in segments:
            sl = s.get("language")
            if sl and sl not in {"auto", "hinglish"} and sl not in detected_langs:
                detected_langs.append(sl)
        if not detected_langs and detected_lang and detected_lang not in {"auto", "hinglish"}:
            detected_langs.append(detected_lang)

        return TranscriptResult(
            text=full_text,
            is_final=True,
            confidence=0.95,
            language=detected_lang,
            detected_languages=detected_langs,
            segments=segments,
            duration_seconds=transcription.get("duration"),
            engine=f"groq-{chosen_model}",
            device="cloud",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class DeepgramSpeechService:
    """Optional cloud transcription backup with rotating Deepgram keys."""

    URL = "https://api.deepgram.com/v1/listen"

    async def transcribe_audio(self, audio_data: bytes, language: Optional[str] = None) -> TranscriptResult:
        import httpx

        started = time.perf_counter()
        keys = settings.deepgram_api_keys_list
        if not keys:
            raise ValueError("Deepgram API key is not configured")
        lang = resolve_whisper_language(language)
        params = {"model": "nova-3", "smart_format": "true", "language": lang or "multi"}
        last_error = "Deepgram transcription failed"
        async with httpx.AsyncClient(timeout=90.0) as client:
            for key in keys:
                try:
                    response = await client.post(
                        self.URL,
                        headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
                        params=params,
                        content=audio_data,
                    )
                    response.raise_for_status()
                    data = response.json()
                    alternative = data["results"]["channels"][0]["alternatives"][0]
                    clean = normalize_clinical_speech_terms(str(alternative.get("transcript") or "").strip())
                    words = alternative.get("words") or []
                    segments = [
                        {"text": str(w.get("word") or ""), "start": float(w.get("start") or 0),
                         "end": float(w.get("end") or 0), "confidence": float(w.get("confidence") or 0)}
                        for w in words if w.get("word")
                    ]
                    return TranscriptResult(
                        text=clean, is_final=True, confidence=float(alternative.get("confidence") or 0),
                        language=lang or "auto", segments=segments,
                        duration_seconds=(data.get("metadata") or {}).get("duration"),
                        engine="deepgram-nova-3", device="cloud",
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
                except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                    last_error = f"Deepgram request failed: {type(exc).__name__}"
                    logger.warning("%s; rotating key if available", last_error)
        raise RuntimeError(last_error)


class SarvamSpeechService:
    """Short-clip backup. Long uploads are split before calling this service."""

    URL = "https://api.sarvam.ai/speech-to-text"

    async def transcribe_audio(self, audio_data: bytes, language: Optional[str] = None) -> TranscriptResult:
        import httpx

        if not settings.SARVAM_API_KEY:
            raise ValueError("Sarvam API key is not configured")
        lang = resolve_whisper_language(language)
        code = f"{lang}-IN" if lang and lang != "auto" else "unknown"
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                self.URL, headers={"api-subscription-key": settings.SARVAM_API_KEY},
                data={"model": settings.SARVAM_MODEL, "mode": "transcribe", "language_code": code},
                files={"file": ("recording.wav", audio_data, "audio/wav")},
            )
            response.raise_for_status()
            data = response.json()
        clean = normalize_clinical_speech_terms(str(data.get("transcript") or "").strip())
        return TranscriptResult(
            text=clean, is_final=True, confidence=0.0,
            language=data.get("language_code") or lang or "auto", engine="sarvam-saaras-v4",
            device="cloud", latency_ms=int((time.perf_counter() - started) * 1000),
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
        # Stream live drafts with large-v3 on CUDA, small on high-spec CPUs (>=11GB RAM & 8+ threads), else ultra-fast tiny.
        total_ram_gb = _get_total_ram_gb()
        configured_stream = getattr(settings, "WHISPER_STREAM_MODEL", "tiny")
        if self.whisper_service.device == "cuda":
            stream_model = self.whisper_service.model_size
        elif (
            configured_stream == "tiny"
            and self.whisper_service.cpu_threads >= 8
            and total_ram_gb >= 11.0
        ):
            stream_model = "small"
        else:
            stream_model = configured_stream
        self.stream_whisper_service = OpenSourceWhisperService(
            language,
            model_size=stream_model,
        )
        self.groq_service = GroqWhisperService(language) if settings.groq_api_keys_list else None
        self.deepgram_service = DeepgramSpeechService() if settings.deepgram_api_keys_list else None
        self.sarvam_service = SarvamSpeechService() if settings.SARVAM_API_KEY else None
        self.google_service = (
            GoogleSpeechService(language) if settings.GOOGLE_APPLICATION_CREDENTIALS else None
        )

    def _has_active_groq(self) -> bool:
        if not self.groq_service or getattr(settings, "WHISPER_LOCAL_ONLY", False):
            return False
        return any(k not in _UNAVAILABLE_GROQ_STT_KEYS for k in settings.groq_api_keys_list)

    def _resolve_stt_cascade(self, model_size: Optional[str] = None) -> list[str]:
        order = list(settings.stt_provider_order_list)
        clean_m = (model_size or "").strip().lower()
        if clean_m in {"tiny", "base", "small", "medium"}:
            return ["local"] + [p for p in order if p != "local"]
        if clean_m in _CLOUD_MODEL_ALIASES and self._has_active_groq():
            return ["groq"] + [p for p in order if p != "groq"]
        return order

    def get_status(self) -> dict[str, Any]:
        """Return honest runtime capabilities for the active machine."""
        cached_models = _list_cached_whisper_models()
        provider_order = settings.stt_provider_order_list
        groq_ready = self._has_active_groq()
        cloud_primary = groq_ready and provider_order[0] == "groq"
        cloud_model = getattr(settings, "GROQ_WHISPER_MODEL", "whisper-large-v3") or "whisper-large-v3"
        live_language = (self.language or "").strip().lower()
        live_cloud_model = "whisper-large-v3-turbo" if live_language in {"", "auto", "hinglish"} else cloud_model
        active_stt_model = live_cloud_model.removeprefix("whisper-") if cloud_primary else self.whisper_service.model_size
        active_stt_engine = (
            f"groq-{live_cloud_model}"
            if cloud_primary
            else f"faster-whisper-{self.whisper_service.model_size}"
        )
        active_device = "cloud" if cloud_primary else self.whisper_service.device
        active_groq_keys = [k for k in settings.groq_api_keys_list if k not in _UNAVAILABLE_GROQ_STT_KEYS]
        return {
            "stt_engine": active_stt_engine,
            "stt_model": active_stt_model,
            "stt_stream_model": self.stream_whisper_service.model_size,
            "live_preview_model": f"faster-whisper-{self.stream_whisper_service.model_size}",
            "live_final_model": active_stt_engine,
            "stt_provider_order": provider_order,
            "local_model": self.whisper_service.model_size,
            "local_device": self.whisper_service.device,
            "cached_models": cached_models,
            "device": active_device,
            "compute_type": self.whisper_service.compute_type,
            "cpu_threads": self.whisper_service.cpu_threads,
            "model_loaded": (
                cloud_primary
                or self.whisper_service.is_model_loaded()
                or self.stream_whisper_service.is_model_loaded()
            ),
            "groq_configured": groq_ready,
            "groq_key_count": len(active_groq_keys) if groq_ready else 0,
            "groq_whisper_model": cloud_model if groq_ready else None,
            "deepgram_configured": bool(self.deepgram_service),
            "sarvam_configured": bool(self.sarvam_service),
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
        """Fast PCM transcription: local stream drafts, local primary / Groq Whisper backup on commits."""
        if streaming or not is_final:
            return await self.stream_whisper_service.transcribe_pcm_array(
                audio_f32,
                language=language,
                beam_size=beam_size,
                is_final=is_final,
            )

        has_speech = audio_f32.size >= 4800 and compute_rms(audio_f32) >= 0.003
        last_result: Optional[TranscriptResult] = None
        for provider in self._resolve_stt_cascade():
            if provider == "local":
                res = await self.whisper_service.transcribe_pcm_array(
                    audio_f32,
                    language=language,
                    beam_size=beam_size,
                    is_final=is_final,
                )
                res.text = normalize_clinical_speech_terms(res.text)
                if res.text or not has_speech:
                    return res
                last_result = res
            elif provider == "groq" and self._has_active_groq() and has_speech:
                try:
                    denoised = _denoise_audio_float32(audio_f32)
                    pcm16 = (np.clip(denoised, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                    wav_bytes = pcm16_to_wav_bytes(pcm16, sample_rate=16000, channels=1)
                    res = await self.groq_service.transcribe_audio(wav_bytes, language)
                    res.text = normalize_clinical_speech_terms(res.text)
                    if res.text:
                        return res
                except Exception as exc:
                    logger.warning("Live commit Groq Whisper failed, failing over cleanly: %s", exc)
            elif provider in {"deepgram", "sarvam"} and has_speech:
                service = self.deepgram_service if provider == "deepgram" else self.sarvam_service
                if service and audio_f32.size <= (25 if provider == "sarvam" else 480) * 16000:
                    try:
                        pcm16 = (np.clip(audio_f32, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                        res = await service.transcribe_audio(
                            pcm16_to_wav_bytes(pcm16, sample_rate=16000, channels=1), language
                        )
                        if res.text:
                            return res
                    except Exception as exc:
                        logger.warning("Live commit %s failed: %s", provider, exc)

        if last_result is not None:
            return last_result
        return await self.whisper_service.transcribe_pcm_array(
            audio_f32,
            language=language,
            beam_size=beam_size,
            is_final=is_final,
        )

    def resolve_service(self, model_size: Optional[str] = None) -> OpenSourceWhisperService:
        """Select requested Whisper model tier (tiny/base/small/medium/large-v3) or configured primary model."""
        clean_size = (model_size or "").strip().lower()
        if clean_size in _CLOUD_MODEL_ALIASES:
            total_ram_gb = _get_total_ram_gb()
            cached = _list_cached_whisper_models()
            if self.whisper_service.device == "cuda" or "large-v3" in cached or total_ram_gb >= 11.0:
                clean_size = "large-v3"
            else:
                clean_size = "small"
        allowed_models = {"tiny", "base", "small", "medium", "large-v3"}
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
        """Transcribe audio following STT_PROVIDER_ORDER (local Whisper -> Groq Cloud -> Google Speech)."""
        clean_m = (model_size or "").strip().lower()
        last_result: Optional[TranscriptResult] = None
        for provider in self._resolve_stt_cascade(model_size):
            if provider == "local":
                target = self.resolve_service(model_size)
                result = await target.transcribe_audio(
                    audio_data,
                    language,
                    progress_callback=progress_callback,
                )
                if result.text or not audio_data:
                    return result
                last_result = result
            elif (
                provider == "groq"
                and self._has_active_groq()
                and audio_data
                and len(audio_data) <= 24 * 1024 * 1024
            ):
                try:
                    groq_model = (
                        clean_m
                        if clean_m in {"large-v3", "large-v3-turbo", "whisper-large-v3-turbo", "turbo"}
                        else None
                    )
                    res = await self.groq_service.transcribe_audio(
                        audio_data,
                        language,
                        model_size=groq_model,
                    )
                    res.text = normalize_clinical_speech_terms(res.text)
                    if res.text:
                        return res
                except Exception as exc:
                    logger.warning("Cloud Groq Whisper failed, failing over to next STT provider: %s", exc)
            elif (
                provider == "google"
                and self.google_service
                and audio_data
                and len(audio_data) <= 10 * 1024 * 1024
            ):
                try:
                    res = await self.google_service.transcribe_audio(audio_data, language)
                    if res.text:
                        return res
                except Exception as exc:
                    logger.warning("Google Speech failed: %s", exc)
            elif provider in {"deepgram", "sarvam"} and audio_data:
                service = self.deepgram_service if provider == "deepgram" else self.sarvam_service
                if service:
                    try:
                        decoded, duration = decode_audio_bytes_to_float32(audio_data)
                        if provider == "sarvam" and duration > 30:
                            continue
                        if decoded.size > 480 * 16000:
                            continue
                        pcm16 = (np.clip(decoded, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                        wav_bytes = pcm16_to_wav_bytes(pcm16, sample_rate=16000, channels=1)
                        res = await service.transcribe_audio(wav_bytes, language)
                        if res.text:
                            return res
                    except Exception as exc:
                        logger.warning("%s transcription failed: %s", provider, exc)

        if last_result is not None:
            return last_result
        return await self.resolve_service(model_size).transcribe_audio(
            audio_data,
            language,
            progress_callback=progress_callback,
        )

    def _detect_spoken_language_hint(
        self,
        audio_f32: np.ndarray,
        requested_lang: Optional[str],
    ) -> Optional[str]:
        """Fast local language-mismatch check (prefers accurate primary model over tiny) before cloud STT."""
        req_resolved = resolve_whisper_language(requested_lang or self.language)
        if not req_resolved or audio_f32.size < 8000:
            return requested_lang
        svc = (
            self.whisper_service
            if self.whisper_service.is_model_loaded()
            else self.stream_whisper_service
        )
        if not svc.is_model_loaded():
            return requested_lang
        engine, model = svc._get_model()
        if engine != "faster-whisper" or model is None or not hasattr(model, "detect_language"):
            return requested_lang
        try:
            step = 16000 * 6
            probe_slice = None
            for offset in range(0, audio_f32.size, step):
                cand = audio_f32[offset : offset + step]
                if compute_rms(cand) >= 0.006:
                    probe_slice = cand
                    break
            if probe_slice is None:
                return requested_lang
            det_lang, det_prob, _ = model.detect_language(probe_slice)
            if det_lang and det_lang != req_resolved and det_prob >= 0.72:
                logger.info(
                    "Detected spoken language %s (prob=%.2f) instead of %s before cloud transcription",
                    det_lang,
                    det_prob,
                    req_resolved,
                )
                return det_lang
        except Exception:
            pass
        return requested_lang

    async def _transcribe_audio_file_groq_chunked(
        self,
        path: Path,
        local_target: OpenSourceWhisperService,
        language: Optional[str] = None,
        requested_model: str = "",
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> Optional[TranscriptResult]:
        """Chunked 1-hour+ Groq Whisper transcription with seamless local per-chunk failover."""
        started = time.perf_counter()
        loop = asyncio.get_running_loop()
        audio_f32, duration = await loop.run_in_executor(None, decode_audio_file_to_float32, path)
        if audio_f32.size == 0:
            return None

        eff_lang = await loop.run_in_executor(
            None, self._detect_spoken_language_hint, audio_f32, language or self.language
        )
        # 480s (~15MB WAV) per chunk stays safely under Groq's 25MB limit across 1h+ consultations
        chunk_samples = GROQ_STT_CHUNK_SECONDS * 16000
        all_segments: list[dict[str, Any]] = []
        text_parts: list[str] = []
        detected_langs: list[str] = []
        engines_used: list[str] = []
        total_samples = int(audio_f32.size)
        groq_model = (
            requested_model
            if requested_model in {"large-v3", "large-v3-turbo", "whisper-large-v3-turbo", "turbo"}
            else None
        )
        failed_providers: set[str] = set()
        cloud_order = [p for p in self._resolve_stt_cascade(requested_model) if p in {"groq", "deepgram", "sarvam"}]

        for start_idx in range(0, total_samples, chunk_samples):
            end_idx = min(total_samples, start_idx + chunk_samples)
            chunk_offset_sec = round(start_idx / 16000.0, 2)
            processed_sec = min(duration, round(end_idx / 16000.0, 2))
            chunk_raw = audio_f32[start_idx:end_idx]

            if compute_rms(chunk_raw) < 0.003:
                if progress_callback:
                    progress_callback(processed_sec, duration, "")
                continue

            denoised = _denoise_audio_float32(chunk_raw)
            res: Optional[TranscriptResult] = None
            chunk_pcm16 = (np.clip(denoised, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            chunk_wav = pcm16_to_wav_bytes(chunk_pcm16, sample_rate=16000, channels=1)
            for provider in cloud_order:
                if provider in failed_providers:
                    continue
                service = {
                    "groq": self.groq_service if self._has_active_groq() else None,
                    "deepgram": self.deepgram_service,
                    "sarvam": self.sarvam_service,
                }.get(provider)
                if service is None:
                    continue
                try:
                    if provider == "sarvam":
                        # Sarvam REST accepts at most 30 seconds per request.
                        parts: list[TranscriptResult] = []
                        for sub_start in range(0, denoised.size, 25 * 16000):
                            sub = denoised[sub_start : sub_start + 25 * 16000]
                            pcm = (np.clip(sub, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                            part = await service.transcribe_audio(
                                pcm16_to_wav_bytes(pcm, sample_rate=16000, channels=1), eff_lang
                            )
                            parts.append(part)
                        res = TranscriptResult(
                            text=" ".join(p.text for p in parts if p.text), is_final=True,
                            language=eff_lang, engine="sarvam-saaras-v4", device="cloud",
                        )
                    elif provider == "groq":
                        res = await service.transcribe_audio(chunk_wav, eff_lang, model_size=groq_model)
                    else:
                        res = await service.transcribe_audio(chunk_wav, eff_lang)
                    if res.text.strip():
                        engines_used.append(res.engine)
                        break
                    res = None
                    failed_providers.add(provider)
                except Exception as exc:
                    logger.warning("%s STT failed at %.1fs; trying next provider: %s", provider, chunk_offset_sec, exc)
                    failed_providers.add(provider)
                    res = None

            if res is None or not res.text.strip():
                res = await local_target.transcribe_pcm_array(
                    denoised,
                    language=eff_lang,
                    is_final=True,
                )
                engines_used.append(res.engine)

            if res and res.text:
                text_parts.append(res.text)
                for seg in res.segments or []:
                    seg_copy = dict(seg)
                    seg_copy["start"] = round(chunk_offset_sec + float(seg.get("start", 0.0)), 2)
                    seg_copy["end"] = round(chunk_offset_sec + float(seg.get("end", 0.0)), 2)
                    all_segments.append(seg_copy)
                for dl in res.detected_languages or ([] if not res.language else [res.language]):
                    if dl and dl not in {"auto", "hinglish"} and dl not in detected_langs:
                        detected_langs.append(dl)
            if progress_callback:
                progress_callback(processed_sec, duration, (res.text if res else ""))

        final_text = normalize_clinical_speech_terms(" ".join(text_parts).strip())
        primary_engine = engines_used[0] if engines_used else "groq-whisper-large-v3"
        return TranscriptResult(
            text=final_text,
            is_final=True,
            confidence=0.95 if all_segments else (0.9 if final_text else 0.0),
            language=detected_langs[0] if detected_langs else (resolve_whisper_language(eff_lang) or eff_lang),
            detected_languages=detected_langs,
            segments=all_segments,
            duration_seconds=round(duration, 2),
            engine=primary_engine,
            device="cloud" if primary_engine.startswith(("groq-", "deepgram-", "sarvam-")) else local_target.device,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def transcribe_audio_file(
        self,
        file_path: str | Path,
        language: Optional[str] = None,
        model_size: Optional[str] = None,
        progress_callback: Optional[Callable[[float, float, str], None]] = None,
    ) -> TranscriptResult:
        """Stream-decode, denoise, and transcribe disk audio files via local-first cascade + Groq backup."""
        path = Path(file_path)
        local_target = self.resolve_service(model_size)
        clean_m = (model_size or "").strip().lower()
        last_result: Optional[TranscriptResult] = None

        for provider in self._resolve_stt_cascade(model_size):
            if provider == "local":
                result = await local_target.transcribe_audio_file(
                    path,
                    language=language,
                    progress_callback=progress_callback,
                )
                if result.text or not path.exists() or path.stat().st_size == 0:
                    return result
                last_result = result
            elif provider in {"groq", "deepgram", "sarvam"} and path.exists() and path.stat().st_size > 0:
                if provider == "groq" and not self._has_active_groq():
                    continue
                if provider == "deepgram" and not self.deepgram_service:
                    continue
                if provider == "sarvam" and not self.sarvam_service:
                    continue
                try:
                    res = await self._transcribe_audio_file_groq_chunked(
                        path=path,
                        local_target=local_target,
                        language=language,
                        requested_model=clean_m,
                        progress_callback=progress_callback,
                    )
                    if res is not None and res.text:
                        return res
                except Exception as exc:
                    logger.warning("Chunked cloud STT failed, failing over to local Whisper: %s", exc)

        if last_result is not None:
            return last_result
        return await local_target.transcribe_audio_file(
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
