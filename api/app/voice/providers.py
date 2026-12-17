"""Pick the speech vendors from config. FastAPI dependencies, so tests can override them."""

from functools import lru_cache

from app.config import settings
from app.voice.base import Synthesizer, Transcriber
from app.voice.fake import FakeSynthesizer, FakeTranscriber
from app.voice.openai_voice import OpenAISynthesizer, OpenAITranscriber


@lru_cache
def get_transcriber() -> Transcriber:
    return FakeTranscriber() if settings.stt_provider == "fake" else OpenAITranscriber()


@lru_cache
def get_synthesizer() -> Synthesizer:
    return FakeSynthesizer() if settings.tts_provider == "fake" else OpenAISynthesizer()
