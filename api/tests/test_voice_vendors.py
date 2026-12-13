"""The spike's vendor adapters against a mock HTTP transport: request shape and response parsing.
This checks our side only; whether each vendor accepts the request is what the spike finds out."""

import json
from collections.abc import Callable, Iterator

import httpx
import pytest

from app.config import settings
from app.schemas.settings import Dialect
from evals.voice_vendors import (
    STT_VENDORS,
    TTS_VENDORS,
    VERBATIM_PROMPT,
    AzureTts,
    DeepgramStt,
    ElevenLabsStt,
    MissingKeyError,
    OpenAIStt,
    OpenAITts,
    azure_ssml,
    synthesize,
)

KEYS = {
    "deepgram_api_key": "dg-key",
    "openai_api_key": "oa-key",
    "elevenlabs_api_key": "el-key",
    "cartesia_api_key": "ca-key",
    "azure_speech_key": "az-key",
    "azure_speech_region": "westeurope",
}


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name, value in KEYS.items():
        monkeypatch.setattr(settings, name, value)
    yield


def _client(
    handler: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request]
) -> httpx.AsyncClient:
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(record))


async def test_deepgram_sends_raw_audio_with_spanish_and_fillers() -> None:
    seen: list[httpx.Request] = []
    body = {"results": {"channels": [{"alternatives": [{"transcript": "yo soy muy cansado"}]}]}}
    async with _client(lambda r: httpx.Response(200, json=body), seen) as client:
        text = await DeepgramStt().transcribe(client, b"AUDIO", "audio/mp4", "x.m4a")
    assert text == "yo soy muy cansado"
    request = seen[0]
    assert request.url.host == "api.deepgram.com"
    assert request.url.params["language"] == "es"
    assert request.url.params["filler_words"] == "true"
    assert request.url.params["model"] == "nova-3"
    assert request.headers["authorization"] == "Token dg-key"
    assert request.headers["content-type"] == "audio/mp4"
    assert request.content == b"AUDIO"


async def test_openai_stt_sends_prompt_only_when_asked() -> None:
    seen: list[httpx.Request] = []
    async with _client(lambda r: httpx.Response(200, json={"text": "hola"}), seen) as client:
        stt = OpenAIStt()
        assert await stt.transcribe(client, b"A", "audio/webm", "x.webm") == "hola"
        await stt.transcribe(client, b"A", "audio/webm", "x.webm", VERBATIM_PROMPT)
    plain, verbatim = (r.read().decode() for r in seen)
    assert 'name="language"' in plain and 'name="prompt"' not in plain
    assert 'name="prompt"' in verbatim and "No corrijas nada" in verbatim
    assert seen[0].headers["authorization"] == "Bearer oa-key"


async def test_elevenlabs_stt_parses_text() -> None:
    seen: list[httpx.Request] = []
    async with _client(lambda r: httpx.Response(200, json={"text": "vale"}), seen) as client:
        assert await ElevenLabsStt().transcribe(client, b"A", "audio/mp4", "x.m4a") == "vale"
    assert seen[0].headers["xi-api-key"] == "el-key"
    assert 'name="language_code"' in seen[0].read().decode()


async def test_http_errors_propagate() -> None:
    async with _client(lambda r: httpx.Response(401, text="bad key"), []) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await DeepgramStt().transcribe(client, b"A", "audio/mp4", "x.m4a")


async def test_missing_key_names_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "deepgram_api_key", "")
    async with _client(lambda r: httpx.Response(200), []) as client:
        with pytest.raises(MissingKeyError, match="DEEPGRAM_API_KEY"):
            await DeepgramStt().transcribe(client, b"A", "audio/mp4", "x.m4a")


def test_registries_build_with_and_without_a_model() -> None:
    for stt in STT_VENDORS.values():
        assert stt(None).model
        assert stt("custom").model == "custom"
    for tts in TTS_VENDORS.values():
        assert tts(None).model
        assert tts("custom").model == "custom"


def test_azure_ssml_escapes_text_and_sets_rate() -> None:
    ssml = azure_ssml("¿Pan & vino <ya>?", "es-AR-ElenaNeural", 0.85)
    assert 'xml:lang="es-AR"' in ssml
    assert '<voice name="es-AR-ElenaNeural">' in ssml
    assert '<prosody rate="-15%">' in ssml
    assert "Pan &amp; vino &lt;ya&gt;" in ssml
    assert "prosody" not in azure_ssml("Hola", "es-ES-ElviraNeural", 1.0)


def test_every_dialect_has_an_azure_and_openai_voice() -> None:
    for dialect in Dialect:
        assert AzureTts().default_voice(dialect)
        assert OpenAITts().default_voice(dialect)


async def test_synthesize_streams_and_times_the_audio() -> None:
    seen: list[httpx.Request] = []
    stream = httpx.ByteStream(b"ID3-mp3-bytes")
    async with _client(lambda r: httpx.Response(200, stream=stream), seen) as client:
        result = await synthesize(client, OpenAITts(), "Hola.", "coral", Dialect.SPAIN, 0.85)
    assert result.audio == b"ID3-mp3-bytes"
    assert 0 <= result.ttfb_s <= result.total_s
    body = json.loads(seen[0].content)
    assert body["speed"] == 0.85
    assert "Madrid" in body["instructions"]


async def test_synthesize_raises_on_error_status() -> None:
    async with _client(lambda r: httpx.Response(400, text="no such voice"), []) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await synthesize(client, AzureTts(), "Hola.", "es-ES-Nope", Dialect.SPAIN)
