"""Speech vendor adapters for the Phase 5 voice spike. Throwaway by design: once the spike picks
vendors, the chosen ones are rewritten properly into `app/voice/` behind the `Transcriber` and
`Synthesizer` protocols (docs/phase-5-plan.md, decision 2).

Each adapter is one HTTP call through a shared `httpx.AsyncClient`, so connections stay warm and
latency measures the vendor, not TLS set-up. Request shapes follow each vendor's public REST docs
as of writing and are checked in tests only against a mock transport: if a vendor rejects a
request, compare it with their current docs first. Model names are CLI options for the same
reason.
"""

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol
from xml.sax.saxutils import escape

import httpx

from app.config import settings
from app.schemas.settings import Dialect

# Asked of STT vendors that take a prompt, to test whether asking for a verbatim transcript keeps
# more of the learner's mistakes (decision 6). In Spanish, since the audio is Spanish.
VERBATIM_PROMPT = (
    "Transcribe exactamente lo que se dice, palabra por palabra, incluidos los errores "
    "gramaticales, las repeticiones y las vacilaciones (eh, em). No corrijas nada."
)


class MissingKeyError(Exception):
    def __init__(self, vendor: str, setting: str) -> None:
        super().__init__(f"{vendor}: set {setting.upper()} in api/.env")


def _key(vendor: str, setting: str) -> str:
    value: str = getattr(settings, setting)
    if not value:
        raise MissingKeyError(vendor, setting)
    return value


# --- Speech to text -------------------------------------------------------------------------


class SttVendor(Protocol):
    name: str
    model: str
    supports_prompt: bool

    async def transcribe(
        self,
        client: httpx.AsyncClient,
        audio: bytes,
        mime: str,
        filename: str,
        prompt: str | None = None,
    ) -> str: ...


@dataclass
class DeepgramStt:
    model: str = "nova-3"
    name: str = "deepgram"
    supports_prompt: bool = False

    async def transcribe(
        self,
        client: httpx.AsyncClient,
        audio: bytes,
        mime: str,
        filename: str,
        prompt: str | None = None,
    ) -> str:
        response = await client.post(
            "https://api.deepgram.com/v1/listen",
            params={
                "model": self.model,
                "language": "es",  # fixed, never detected (decision 7)
                "punctuate": "true",
                "filler_words": "true",  # verbatim (decision 6)
                "smart_format": "false",
            },
            headers={
                "Authorization": f"Token {_key(self.name, 'deepgram_api_key')}",
                "Content-Type": mime,
            },
            content=audio,
        )
        response.raise_for_status()
        return str(response.json()["results"]["channels"][0]["alternatives"][0]["transcript"])


@dataclass
class OpenAIStt:
    model: str = "gpt-4o-transcribe"
    name: str = "openai"
    supports_prompt: bool = True

    async def transcribe(
        self,
        client: httpx.AsyncClient,
        audio: bytes,
        mime: str,
        filename: str,
        prompt: str | None = None,
    ) -> str:
        data = {"model": self.model, "language": "es", "response_format": "json"}
        if prompt:
            data["prompt"] = prompt
        response = await client.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {_key(self.name, 'openai_api_key')}"},
            data=data,
            files={"file": (filename, audio, mime)},
        )
        response.raise_for_status()
        return str(response.json()["text"])


@dataclass
class ElevenLabsStt:
    model: str = "scribe_v1"
    name: str = "elevenlabs"
    supports_prompt: bool = False

    async def transcribe(
        self,
        client: httpx.AsyncClient,
        audio: bytes,
        mime: str,
        filename: str,
        prompt: str | None = None,
    ) -> str:
        response = await client.post(
            "https://api.elevenlabs.io/v1/speech-to-text",
            headers={"xi-api-key": _key(self.name, "elevenlabs_api_key")},
            data={"model_id": self.model, "language_code": "es", "tag_audio_events": "false"},
            files={"file": (filename, audio, mime)},
        )
        response.raise_for_status()
        return str(response.json()["text"])


STT_VENDORS: dict[str, Callable[[str | None], SttVendor]] = {
    "deepgram": lambda model: DeepgramStt(model) if model else DeepgramStt(),
    "openai": lambda model: OpenAIStt(model) if model else OpenAIStt(),
    "elevenlabs": lambda model: ElevenLabsStt(model) if model else ElevenLabsStt(),
}


# --- Text to speech -------------------------------------------------------------------------


@dataclass(frozen=True)
class Synthesis:
    audio: bytes
    ttfb_s: float  # request sent -> first audio byte received
    total_s: float  # request sent -> last audio byte received


async def _timed_stream(client: httpx.AsyncClient, request: httpx.Request) -> Synthesis:
    started = perf_counter()
    first: float | None = None
    chunks: list[bytes] = []
    response = await client.send(request, stream=True)
    try:
        if response.is_error:
            await response.aread()
            response.raise_for_status()
        async for chunk in response.aiter_bytes():
            if chunk and first is None:
                first = perf_counter()
            chunks.append(chunk)
    finally:
        await response.aclose()
    done = perf_counter()
    return Synthesis(b"".join(chunks), (first or done) - started, done - started)


class TtsVendor(Protocol):
    name: str
    model: str
    supports_speed: bool

    def default_voice(self, dialect: Dialect) -> str | None: ...

    def request(
        self, client: httpx.AsyncClient, text: str, voice: str, dialect: Dialect, speed: float
    ) -> httpx.Request: ...


@dataclass
class ElevenLabsTts:
    model: str = "eleven_flash_v2_5"
    name: str = "elevenlabs"
    supports_speed: bool = True

    def default_voice(self, dialect: Dialect) -> str | None:
        return None  # voice ids come from your voice library: pass --voice

    def request(
        self, client: httpx.AsyncClient, text: str, voice: str, dialect: Dialect, speed: float
    ) -> httpx.Request:
        body: dict[str, object] = {"text": text, "model_id": self.model, "language_code": "es"}
        if speed != 1.0:
            body["voice_settings"] = {"speed": speed}
        return client.build_request(
            "POST",
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": _key(self.name, "elevenlabs_api_key")},
            json=body,
        )


@dataclass
class CartesiaTts:
    """Speed is not sent: check Cartesia's current docs for a speed control before rating 0.85x."""

    model: str = "sonic-2"
    name: str = "cartesia"
    supports_speed: bool = False

    def default_voice(self, dialect: Dialect) -> str | None:
        return None  # pick Spanish voices in Cartesia's library: pass --voice

    def request(
        self, client: httpx.AsyncClient, text: str, voice: str, dialect: Dialect, speed: float
    ) -> httpx.Request:
        return client.build_request(
            "POST",
            "https://api.cartesia.ai/tts/bytes",
            headers={
                "X-API-Key": _key(self.name, "cartesia_api_key"),
                "Cartesia-Version": "2025-04-16",
            },
            json={
                "model_id": self.model,
                "transcript": text,
                "voice": {"mode": "id", "id": voice},
                "language": "es",
                "output_format": {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000},
            },
        )


# Accent instructions for OpenAI's instructable TTS model, which has no regional voices.
_OPENAI_ACCENTS = {
    Dialect.NEUTRAL: "neutral Latin American Spanish, clearly articulated",
    Dialect.SPAIN: "Spanish from central Spain (Madrid)",
    Dialect.MEXICO: "Mexican Spanish (Mexico City)",
    Dialect.ARGENTINA: "Rioplatense Spanish from Buenos Aires, with voseo intonation",
}


@dataclass
class OpenAITts:
    model: str = "gpt-4o-mini-tts"
    name: str = "openai"
    supports_speed: bool = True

    def default_voice(self, dialect: Dialect) -> str | None:
        return "coral"

    def request(
        self, client: httpx.AsyncClient, text: str, voice: str, dialect: Dialect, speed: float
    ) -> httpx.Request:
        body: dict[str, object] = {
            "model": self.model,
            "voice": voice,
            "input": text,
            "response_format": "mp3",
            "instructions": (
                f"Speak in {_OPENAI_ACCENTS[dialect]}, as a friendly conversation partner "
                "talking with a Spanish learner. Natural pace, warm tone."
            ),
        }
        if speed != 1.0:
            body["speed"] = speed
        return client.build_request(
            "POST",
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {_key(self.name, 'openai_api_key')}"},
            json=body,
        )


# Azure has regional neural voices, which is why it is in the comparison (decision 13).
_AZURE_VOICES = {
    Dialect.NEUTRAL: "es-US-PalomaNeural",
    Dialect.SPAIN: "es-ES-ElviraNeural",
    Dialect.MEXICO: "es-MX-DaliaNeural",
    Dialect.ARGENTINA: "es-AR-ElenaNeural",
}


def azure_ssml(text: str, voice: str, speed: float) -> str:
    lang = "-".join(voice.split("-")[:2])  # "es-ES-ElviraNeural" -> "es-ES"
    body = escape(text)
    if speed != 1.0:
        body = f'<prosody rate="{round((speed - 1) * 100):+d}%">{body}</prosody>'
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{lang}">'
        f'<voice name="{voice}">{body}</voice></speak>'
    )


@dataclass
class AzureTts:
    model: str = "neural"
    name: str = "azure"
    supports_speed: bool = True

    def default_voice(self, dialect: Dialect) -> str | None:
        return _AZURE_VOICES[dialect]

    def request(
        self, client: httpx.AsyncClient, text: str, voice: str, dialect: Dialect, speed: float
    ) -> httpx.Request:
        region = _key(self.name, "azure_speech_region")
        return client.build_request(
            "POST",
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            headers={
                "Ocp-Apim-Subscription-Key": _key(self.name, "azure_speech_key"),
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
                "User-Agent": "charla-voice-spike",
            },
            content=azure_ssml(text, voice, speed).encode(),
        )


TTS_VENDORS: dict[str, Callable[[str | None], TtsVendor]] = {
    "elevenlabs": lambda model: ElevenLabsTts(model) if model else ElevenLabsTts(),
    "cartesia": lambda model: CartesiaTts(model) if model else CartesiaTts(),
    "openai": lambda model: OpenAITts(model) if model else OpenAITts(),
    "azure": lambda model: AzureTts(model) if model else AzureTts(),
}


async def synthesize(
    client: httpx.AsyncClient,
    vendor: TtsVendor,
    text: str,
    voice: str,
    dialect: Dialect,
    speed: float = 1.0,
) -> Synthesis:
    return await _timed_stream(client, vendor.request(client, text, voice, dialect, speed))
