"""Speech providers that need no key: for local development without an OpenAI account, and for
tests. Select with STT_PROVIDER=fake / TTS_PROVIDER=fake."""

import io
import math
import struct
import wave

from app.schemas.settings import Dialect

FAKE_TRANSCRIPT = "Hola, yo soy muy cansado hoy."


class FakeTranscriber:
    def __init__(self, text: str = FAKE_TRANSCRIPT) -> None:
        self.text = text
        self.calls: list[tuple[int, str]] = []  # (audio bytes, mime type)

    async def transcribe(self, audio: bytes, mime_type: str) -> str:
        self.calls.append((len(audio), mime_type))
        return self.text


def tone(seconds: float, hz: float = 440.0, rate: int = 8000) -> bytes:
    """A quiet sine tone as WAV, so playback can be heard and tested in a real browser."""
    frames = b"".join(
        struct.pack("<h", int(3000 * math.sin(2 * math.pi * hz * i / rate)))
        for i in range(int(seconds * rate))
    )
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames)
    return out.getvalue()


class FakeSynthesizer:
    """A tone whose length grows with the text, so sentence order is audible."""

    mime_type = "audio/wav"

    def __init__(self) -> None:
        self.calls: list[tuple[str, Dialect]] = []
        self.error: Exception | None = None

    async def synthesize(self, text: str, dialect: Dialect) -> bytes:
        self.calls.append((text, dialect))
        if self.error is not None:
            raise self.error
        return tone(min(0.2 + len(text) / 100, 1.5))
