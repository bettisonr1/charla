"""OpenAI speech-to-text and text-to-speech, chosen in the Phase 5 spike.

The spike showed that asking for a verbatim transcript matters: without the prompt the flagship
model kept only 21 of 30 recorded mistakes, with it 27 (docs/phase-5-plan.md, "Spike results").
"""

from typing import Any

import httpx
import structlog

from app.config import settings
from app.schemas.settings import Dialect
from app.voice.base import VoiceUnavailableError

log = structlog.get_logger()

API = "https://api.openai.com/v1"

# Sent with every transcription. In Spanish, since the audio is Spanish (decision 6).
VERBATIM_PROMPT = (
    "Transcribe exactamente lo que se dice, palabra por palabra, incluidos los errores "
    "gramaticales, las repeticiones y las vacilaciones (eh, em). No corrijas nada."
)

# File extension per MIME type: the API infers the format from the upload's filename.
EXTENSIONS = {
    "audio/webm": "webm",
    "audio/mp4": "mp4",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}

# OpenAI has no regional voices, but its TTS model takes instructions (decision 13).
ACCENTS = {
    Dialect.NEUTRAL: "neutral Latin American Spanish, clearly articulated",
    Dialect.SPAIN: "Spanish from central Spain (Madrid)",
    Dialect.MEXICO: "Mexican Spanish (Mexico City)",
    Dialect.ARGENTINA: "Rioplatense Spanish from Buenos Aires",
}

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    """One long-lived client, so requests reuse warm connections: a cold TLS handshake costs
    100-200 ms, a large slice of the latency budget (plan, "Voice module")."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=API, timeout=httpx.Timeout(30, connect=5))
    return _client


def _headers() -> dict[str, str]:
    if not settings.openai_api_key:
        raise VoiceUnavailableError("Voice isn't set up: OPENAI_API_KEY is missing.")
    return {"Authorization": f"Bearer {settings.openai_api_key}"}


async def _post(path: str, **kwargs: Any) -> httpx.Response:
    try:
        response = await _http().post(path, headers=_headers(), **kwargs)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        # The body explains rejections (bad key, bad format); log its size, not user content.
        log.warning("openai_voice_error", path=path, status=exc.response.status_code)
        raise VoiceUnavailableError("The speech service rejected the request.") from exc
    except httpx.HTTPError as exc:
        log.warning("openai_voice_unreachable", path=path, error=type(exc).__name__)
        raise VoiceUnavailableError("The speech service couldn't be reached.") from exc
    return response


class OpenAITranscriber:
    async def transcribe(self, audio: bytes, mime_type: str) -> str:
        extension = EXTENSIONS.get(mime_type, "webm")
        response = await _post(
            "/audio/transcriptions",
            data={
                "model": settings.stt_model,
                "language": "es",  # fixed, never detected (decision 7)
                "prompt": VERBATIM_PROMPT,
                "response_format": "json",
            },
            files={"file": (f"clip.{extension}", audio, mime_type)},
        )
        return str(response.json()["text"]).strip()


class OpenAISynthesizer:
    mime_type = "audio/mpeg"

    async def synthesize(self, text: str, dialect: Dialect) -> bytes:
        response = await _post(
            "/audio/speech",
            json={
                "model": settings.tts_model,
                "voice": settings.tts_voice,
                "input": text,
                "response_format": "mp3",
                "instructions": (
                    f"Speak in {ACCENTS[dialect]}, as a friendly conversation partner talking "
                    "with a Spanish learner. Natural pace, warm tone."
                ),
            },
        )
        return response.content
