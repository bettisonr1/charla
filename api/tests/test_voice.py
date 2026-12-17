"""Voice in and out: sentence splitting, the transcribe endpoint, and speech over the chat socket.
Speech vendors are faked (conftest); nothing here calls OpenAI."""

import asyncio
import base64
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.schemas.conversation import InputMode
from app.schemas.settings import Dialect
from app.voice.base import VoiceUnavailableError
from app.voice.fake import FakeSynthesizer, FakeTranscriber
from app.voice.openai_voice import VERBATIM_PROMPT, OpenAISynthesizer, OpenAITranscriber
from app.voice.speaker import Speaker
from app.voice.splitter import SentenceSplitter, speakable
from tests.conftest import FakeLLM, FakeStore

# --- Sentence splitter ----------------------------------------------------------------------


def _split(text: str, step: int = 1) -> list[str]:
    """Feed `text` in chunks of `step` characters, as a stream would, then flush."""
    splitter = SentenceSplitter()
    out: list[str] = []
    for i in range(0, len(text), step):
        out += splitter.feed(text[i : i + step])
    return out + splitter.flush()


@pytest.mark.parametrize("step", [1, 3, 1000])
def test_splits_on_sentence_ends_however_the_text_is_chunked(step: int) -> None:
    text = "¡Hola! ¿Qué tal estás? Yo bien… Gracias."
    assert _split(text, step) == ["¡Hola!", "¿Qué tal estás?", "Yo bien…", "Gracias."]


def test_keeps_abbreviations_and_numbers_inside_a_sentence() -> None:
    text = "El Sr. García pagó 6,50 euros, unos 3.5 kilos y 10.000 pesos. Vale, p. ej. mañana."
    assert _split(text, 2) == [
        "El Sr. García pagó 6,50 euros, unos 3.5 kilos y 10.000 pesos.",
        "Vale, p. ej. mañana.",
    ]


def test_waits_at_a_chunk_boundary_instead_of_guessing() -> None:
    splitter = SentenceSplitter()
    assert splitter.feed("Vale.") == []  # "Vale.5" would be a number; wait for the next char
    assert splitter.feed(" ") == []  # "Vale. y..." would carry on; wait for the next word
    assert splitter.feed("Y") == ["Vale."]
    assert splitter.flush() == ["Y"]


def test_a_lower_case_word_after_an_end_mark_continues_the_sentence() -> None:
    assert _split("Bueno… y tú, ¿qué dices? Nada.") == ["Bueno… y tú, ¿qué dices?", "Nada."]


def test_closing_quotes_and_line_breaks() -> None:
    assert _split("Dijo «¡ya voy!» y se fue.\nAdiós") == ["Dijo «¡ya voy!» y se fue.", "Adiós"]
    assert _split("Es «genial». Sí.") == ["Es «genial».", "Sí."]


def test_removes_markdown_and_emoji_before_speaking() -> None:
    assert speakable("**Muy** bien 😀 #hola") == "Muy bien hola"
    assert _split("😀 ") == []


# --- POST /voice/transcribe -----------------------------------------------------------------


def _upload(client: TestClient, data: bytes = b"OPUS", mime: str = "audio/webm;codecs=opus"):  # type: ignore[no-untyped-def]
    return client.post("/voice/transcribe", files={"audio": ("clip.webm", data, mime)})


def test_transcribe_returns_the_text(client: TestClient, transcriber: FakeTranscriber) -> None:
    transcriber.text = "  yo soy muy cansado  "
    response = _upload(client)
    assert response.status_code == 200
    assert response.json() == {"text": "yo soy muy cansado"}
    assert transcriber.calls == [(4, "audio/webm")]  # codecs parameter stripped


def test_transcribe_accepts_ios_recordings(client: TestClient) -> None:
    assert _upload(client, mime="audio/mp4").status_code == 200


def test_transcribe_rejects_bad_uploads(
    client: TestClient, transcriber: FakeTranscriber, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _upload(client, mime="video/x-matroska").status_code == 415
    assert _upload(client, data=b"").status_code == 422
    monkeypatch.setattr(settings, "max_clip_bytes", 3)
    assert _upload(client, data=b"1234").status_code == 413
    assert transcriber.calls == []


def test_transcribe_reports_nothing_recognised(
    client: TestClient, transcriber: FakeTranscriber
) -> None:
    transcriber.text = "   "
    response = _upload(client)
    assert response.status_code == 422
    assert "No speech" in response.json()["detail"]


def test_transcribe_vendor_failure_is_502(
    client: TestClient, transcriber: FakeTranscriber, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(audio: bytes, mime_type: str) -> str:
        raise VoiceUnavailableError("The speech service couldn't be reached.")

    monkeypatch.setattr(transcriber, "transcribe", fail)
    response = _upload(client)
    assert response.status_code == 502
    assert "couldn't be reached" in response.json()["detail"]


_UUID = UUID(int=7)


# --- Speech over the chat WebSocket ---------------------------------------------------------


def _create(client: TestClient) -> str:
    return str(client.post("/conversations", json={"scenario": "Un restaurante"}).json()["id"])


def _collect(ws, until: str) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    events = []
    while True:
        event = ws.receive_json()
        events.append(event)
        if event["type"] == until:
            return events


def _audio(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e["type"] == "audio"]


def test_voice_message_is_saved_with_its_mode_and_corrected_as_voice(
    client: TestClient, store: FakeStore, llm: FakeLLM
) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json(
            {
                "type": "message",
                "content": "yo soy cansado",
                "input_mode": "voice",
                "audio_ms": 2100,
                "speech_ms": 1650,
            }
        )
        _collect(ws, "message_done")
    user = next(m for m in store.messages if m.role == "user")
    assert (user.input_mode, user.audio_ms, user.speech_ms) == ("voice", 2100, 1650)
    assert llm.correct_calls[-1][3] is InputMode.VOICE
    detail = client.get(f"/conversations/{cid}").json()
    assert [m["input_mode"] for m in detail["messages"]] == ["text", "voice", "text"]


def test_a_negative_speech_span_is_rejected(client: TestClient, store: FakeStore) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json({"type": "message", "content": "hola", "input_mode": "voice", "speech_ms": -5})
        assert ws.receive_json()["type"] == "error"
    assert not any(m.role == "user" for m in store.messages)


def test_typed_messages_still_default_to_text(client: TestClient, store: FakeStore) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json({"type": "message", "content": "Hola"})
        _collect(ws, "message_done")
    user = next(m for m in store.messages if m.role == "user")
    assert (user.input_mode, user.audio_ms) == ("text", None)


def test_with_speech_on_each_sentence_is_spoken_in_order(
    client: TestClient, llm: FakeLLM, synthesizer: FakeSynthesizer
) -> None:
    llm.chunks = ["¡Hola! Bien", "venido. ¿Qué ", "quieres?"]
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws?speech=1") as ws:
        events = _collect(ws, "audio_done")
    audio = _audio(events)
    assert [a["seq"] for a in audio] == [0, 1, 2]
    assert {a["mime"] for a in audio} == {"audio/wav"}
    assert base64.b64decode(audio[0]["data"])[:4] == b"RIFF"
    assert [text for text, _ in synthesizer.calls] == ["¡Hola!", "Bienvenido.", "¿Qué quieres?"]
    assert {dialect for _, dialect in synthesizer.calls} == {Dialect.NEUTRAL}
    types = [e["type"] for e in events]
    assert types.index("token") < types.index("audio")  # text first, never blocked on audio


def test_without_speech_nothing_is_synthesised(
    client: TestClient, synthesizer: FakeSynthesizer
) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        events = _collect(ws, "message_done")
        ws.send_json({"type": "message", "content": "Hola"})
        events += _collect(ws, "message_done")
    assert _audio(events) == []
    assert synthesizer.calls == []


def test_speech_can_be_turned_on_mid_conversation(
    client: TestClient, synthesizer: FakeSynthesizer
) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json({"type": "speech", "enabled": True})
        ws.send_json({"type": "message", "content": "Hola"})
        events = _collect(ws, "audio_done")
    assert len(_audio(events)) == 1


def test_a_speech_failure_leaves_the_text_reply_intact(
    client: TestClient, store: FakeStore, synthesizer: FakeSynthesizer
) -> None:
    synthesizer.error = VoiceUnavailableError("down")
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws?speech=1") as ws:
        events = _collect(ws, "message_done")
        if not any(e["type"] == "audio_unavailable" for e in events):
            events += _collect(ws, "audio_unavailable")
    assert not any(e["type"] == "error" for e in events)
    assert [m.role for m in store.messages] == ["assistant"]


class _GatedSynthesizer(FakeSynthesizer):
    """Hangs on the second sentence it is asked for, until cancelled."""

    async def synthesize(self, text: str, dialect: Dialect) -> bytes:
        if len(self.calls) == 1:
            self.calls.append((text, dialect))
            await asyncio.Event().wait()
        return await super().synthesize(text, dialect)


def test_a_new_message_stops_the_previous_replys_audio_before_the_ack(
    client: TestClient, llm: FakeLLM
) -> None:
    from app.main import app
    from app.voice.providers import get_synthesizer

    gated = _GatedSynthesizer()
    app.dependency_overrides[get_synthesizer] = lambda: gated
    llm.chunks = ["Primera frase. ", "Segunda frase."]
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws?speech=1") as ws:
        opener = _collect(ws, "audio")  # sentence 1 spoken; sentence 2 hangs
        ws.send_json({"type": "message", "content": "Hola", "input_mode": "voice"})
        events = _collect(ws, "audio_done")
    acked = [e["type"] for e in events].index("user_message_saved")
    assert [a["seq"] for a in _audio(opener)] == [0]
    assert _audio(events[:acked]) == []
    assert [a["seq"] for a in _audio(events[acked:])] == [0, 1]  # the new reply's own audio


def test_timing_reports_are_accepted_silently(client: TestClient) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json({"type": "timing", "release_to_audio_ms": 1830})
        ws.send_json({"type": "message", "content": "Hola"})
        assert ws.receive_json()["type"] == "user_message_saved"


def test_unknown_frames_get_an_error(client: TestClient) -> None:
    cid = _create(client)
    with client.websocket_connect(f"/conversations/{cid}/ws") as ws:
        _collect(ws, "message_done")
        ws.send_json({"type": "dance"})
        assert ws.receive_json()["type"] == "error"


async def test_speaker_stop_is_safe_to_repeat() -> None:
    sent: list[dict[str, Any]] = []

    async def send(event: dict[str, Any]) -> None:
        sent.append(event)

    speaker = Speaker(send, FakeSynthesizer(), Dialect.SPAIN, conversation_id=_UUID, started=0.0)
    speaker.feed("Hola. ")
    await speaker.stop()
    await speaker.stop()
    assert not any(e["type"] == "audio_done" for e in sent)


async def test_speaker_speaks_the_unterminated_tail_on_finish() -> None:
    sent: list[dict[str, Any]] = []

    async def send(event: dict[str, Any]) -> None:
        sent.append(event)

    synth = FakeSynthesizer()
    speaker = Speaker(send, synth, Dialect.MEXICO, conversation_id=_UUID, started=0.0)
    speaker.feed("Hola. Hasta luego")
    speaker.finish()
    await speaker.done()
    assert [t for t, _ in synth.calls] == ["Hola.", "Hasta luego"]
    assert [e["type"] for e in sent] == ["audio", "audio", "audio_done"]


# --- OpenAI request shapes (mock transport; never the real API) -----------------------------


@pytest.fixture
def openai_mock(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    from app.voice import openai_voice

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/transcriptions"):
            return httpx.Response(200, json={"text": " yo soy muy cansado "})
        return httpx.Response(200, content=b"ID3mp3")

    client = httpx.AsyncClient(base_url=openai_voice.API, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(openai_voice, "_client", client)
    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    return seen


async def test_openai_transcription_sends_the_verbatim_prompt(
    openai_mock: list[httpx.Request],
) -> None:
    text = await OpenAITranscriber().transcribe(b"AAC", "audio/mp4")
    assert text == "yo soy muy cansado"
    body = openai_mock[0].read().decode()
    assert 'name="language"\r\n\r\nes' in body
    assert VERBATIM_PROMPT in body
    assert 'filename="clip.mp4"' in body
    assert settings.stt_model in body
    assert openai_mock[0].headers["authorization"] == "Bearer sk-test"


async def test_openai_speech_asks_for_the_dialect(openai_mock: list[httpx.Request]) -> None:
    audio = await OpenAISynthesizer().synthesize("Hola.", Dialect.ARGENTINA)
    assert audio == b"ID3mp3"
    assert b"Buenos Aires" in openai_mock[0].read()


async def test_openai_without_a_key_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_api_key", "")
    with pytest.raises(VoiceUnavailableError, match="OPENAI_API_KEY"):
        await OpenAITranscriber().transcribe(b"x", "audio/webm")
