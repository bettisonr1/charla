"""The two interfaces every speech vendor implements."""

from typing import Protocol

from app.schemas.settings import Dialect


class VoiceUnavailableError(Exception):
    """The vendor is not configured (no key) or could not be reached. Message is user-facing."""


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, mime_type: str) -> str:
        """Spanish speech to text, kept as verbatim as the vendor allows (decision 6)."""
        ...


class Synthesizer(Protocol):
    mime_type: str  # of the audio `synthesize` returns, e.g. "audio/mpeg"

    async def synthesize(self, text: str, dialect: Dialect) -> bytes:
        """One sentence of Spanish to audio, in a voice for the conversation's dialect."""
        ...
