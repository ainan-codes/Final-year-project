"""Sarvam AI Real-time Speech-to-Text Service for Indian languages and English."""

import asyncio
import base64
import logging
from typing import AsyncGenerator, Optional

import aiohttp

logger = logging.getLogger(__name__)


class SarvamSTTService:
    """Real-time streaming speech-to-text using Sarvam AI API."""

    def __init__(self, api_key: str, model: str = "saarunspeech:latest"):
        """Initialize Sarvam STT service.
        
        Args:
            api_key: Sarvam API key
            model: Model identifier (default: saarunspeech:latest)
        """
        self.api_key = api_key
        self.model = model
        self.base_url = "https://api.sarvam.ai"
        self.timeout = aiohttp.ClientTimeout(total=None, connect=30, sock_connect=30, sock_read=None)

    async def transcribe_stream(
        self, audio_generator: AsyncGenerator[bytes, None], language: str = "en"
    ) -> AsyncGenerator[str, None]:
        """Stream audio and get real-time transcription.
        
        Args:
            audio_generator: Async generator yielding audio chunks in bytes
            language: Language code (en, hi, etc.)
            
        Yields:
            Transcribed text chunks
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        url = f"{self.base_url}/stream"
        
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            # Collect audio data
            audio_data = b""
            async for chunk in audio_generator:
                audio_data += chunk
                
                # Send chunks for transcription when we have enough data
                if len(audio_data) >= 16000:  # ~1 second at 16kHz
                    try:
                        result = await self._transcribe_chunk(session, headers, audio_data, language)
                        if result:
                            yield result
                        audio_data = b""
                    except Exception as e:
                        logger.warning(f"Sarvam transcription error: {e}")
                        continue
            
            # Final chunk
            if audio_data:
                try:
                    result = await self._transcribe_chunk(session, headers, audio_data, language)
                    if result:
                        yield result
                except Exception as e:
                    logger.warning(f"Sarvam final transcription error: {e}")

    async def _transcribe_chunk(
        self, session: aiohttp.ClientSession, headers: dict, audio_data: bytes, language: str
    ) -> Optional[str]:
        """Transcribe a single audio chunk."""
        try:
            # Encode audio as base64
            audio_b64 = base64.b64encode(audio_data).decode("utf-8")

            payload = {
                "model": self.model,
                "audio": audio_b64,
                "language_code": self._map_language_code(language),
            }

            async with session.post(
                f"{self.base_url}/speech-to-text",
                json=payload,
                headers=headers,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("status") == "success":
                        return data.get("transcript", "").strip()
                else:
                    logger.warning(f"Sarvam API error: {resp.status}")
                    return None
        except asyncio.TimeoutError:
            logger.warning("Sarvam API timeout")
            return None
        except Exception as e:
            logger.error(f"Sarvam transcription error: {e}")
            return None

    @staticmethod
    def _map_language_code(language: str) -> str:
        """Map language code to Sarvam language code."""
        mapping = {
            "en": "en-IN",
            "hi": "hi-IN",
            "ta": "ta-IN",
            "te": "te-IN",
            "ml": "ml-IN",
            "kn": "kn-IN",
            "bn": "bn-IN",
            "mr": "mr-IN",
            "gu": "gu-IN",
            "pa": "pa-IN",
        }
        return mapping.get(language, "en-IN")

    async def transcribe_file(self, audio_path: str, language: str = "en") -> str:
        """Transcribe a complete audio file.
        
        Args:
            audio_path: Path to audio file
            language: Language code
            
        Returns:
            Transcribed text
        """
        try:
            with open(audio_path, "rb") as f:
                audio_data = f.read()

            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }

            audio_b64 = base64.b64encode(audio_data).decode("utf-8")
            payload = {
                "model": self.model,
                "audio": audio_b64,
                "language_code": self._map_language_code(language),
            }

            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.post(
                    f"{self.base_url}/speech-to-text",
                    json=payload,
                    headers=headers,
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("status") == "success":
                            return data.get("transcript", "").strip()
                        else:
                            logger.error(f"Sarvam error: {data.get('message')}")
                            return ""
                    else:
                        logger.error(f"Sarvam API error: {resp.status}")
                        return ""
        except Exception as e:
            logger.error(f"Sarvam file transcription error: {e}")
            return ""
