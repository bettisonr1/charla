"""Conversation endpoints: create/list/get over HTTP, and the chat itself over a WebSocket.

WebSocket protocol (JSON text frames):

  client -> server   {"type": "message", "content": "<the learner's text>",
                      "input_mode": "text" | "voice", "audio_ms": <recording length, voice only>}
                     {"type": "speech", "enabled": true | false}
                     {"type": "timing", "release_to_audio_ms": <mic release to first audio>}
  server -> client   {"type": "user_message_saved", "id": "<message id>"}
                     {"type": "corrections", "message_id": "<id>", "corrections": [<located>]}
                     {"type": "token", "text": "<next chunk of the agent's reply>"}
                     {"type": "message_done", "id": "<message id>", "content": "<full reply>"}
                     {"type": "error", "detail": "<what went wrong>"}
                     {"type": "audio", "seq": <n>, "mime": "<type>", "data": "<base64>"}
                     {"type": "audio_done"}
                     {"type": "audio_unavailable"}

On connect, the server replies first if the agent has not spoken yet (a new conversation) or if
the last stored message is the learner's and has no reply (an interrupted turn), unless the
conversation has ended. Corrections arrive whenever the separate correction call finishes, never
blocking the reply; a failed correction call sends nothing. After the conversation is ended, every
message gets an error event. Closing code 4404 means the conversation does not exist.

Voice (docs/phase-5-plan.md): a spoken message arrives as text, transcribed beforehand by
POST /voice/transcribe, tagged input_mode "voice". With `?speech=1` on the URL, or after a
"speech" frame turns it on, each reply is also spoken: "audio" frames carry one sentence each, in
seq order, and may keep arriving after message_done; "audio_done" ends them. A new learner message
stops the previous reply's audio before user_message_saved is sent, so every audio frame after
that ack belongs to the new reply.
"""

import json
from time import perf_counter
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from app import memory_sweep, pending
from app.corrections import check_message, normalize
from app.llm import LLM, LLMUnavailableError, get_llm
from app.memory import practice_lines
from app.models import Conversation
from app.prompts import build_system_prompt, to_api_messages
from app.schemas.conversation import (
    ClientFrame,
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationSummary,
    InputMode,
    MessageOut,
    SpeechToggle,
    TargetOut,
    TimingReport,
)
from app.schemas.correction import StoredCorrections
from app.schemas.settings import Dialect, Level
from app.store import Store, StoreFactory, get_store, get_store_factory
from app.summary import build_summary
from app.voice.base import Synthesizer
from app.voice.providers import get_synthesizer
from app.voice.speaker import ClientGoneError, Speaker

log = structlog.get_logger()

router = APIRouter(prefix="/conversations", tags=["conversations"])

StoreDep = Annotated[Store, Depends(get_store)]
LLMDep = Annotated[LLM, Depends(get_llm)]
SynthesizerDep = Annotated[Synthesizer, Depends(get_synthesizer)]
StoreFactoryDep = Annotated[StoreFactory, Depends(get_store_factory)]

_frames: TypeAdapter[ClientFrame] = TypeAdapter(ClientFrame)

CLOSE_NOT_FOUND = 4404
# How long ending a conversation waits for corrections still in flight before summarising.
SUMMARY_WAIT_SECONDS = 5.0


@router.post("", response_model=ConversationOut, status_code=201)
async def create_conversation(
    body: ConversationCreate, store: StoreDep, open_store: StoreFactoryDep, llm: LLMDep
) -> Conversation:
    conversation = await store.create_conversation(body.scenario.strip())
    targets = await memory_sweep.pick_targets(store, conversation.id)
    log.info(
        "conversation_created",
        conversation_id=str(conversation.id),
        scenario_length=len(conversation.scenario),
        level=conversation.level,
        dialect=conversation.dialect,
        targets=len(targets),
    )
    # Catch up on conversations that were left open rather than ended (decision 3).
    memory_sweep.spawn(memory_sweep.catch_up(open_store, llm))
    return conversation


@router.get("", response_model=list[ConversationOut])
async def list_conversations(store: StoreDep) -> list[Conversation]:
    return await store.list_conversations()


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(conversation_id: UUID, store: StoreDep) -> ConversationDetail:
    conversation = await store.get_conversation(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = await store.list_messages(conversation_id)
    targets = await store.list_targets(conversation_id)
    return ConversationDetail(
        id=conversation.id,
        scenario=conversation.scenario,
        level=Level(conversation.level),
        dialect=Dialect(conversation.dialect),
        created_at=conversation.created_at,
        ended_at=conversation.ended_at,
        messages=[MessageOut.model_validate(m) for m in messages],
        targets=[TargetOut(id=t.id, label=t.label) for t in targets],
    )


@router.post("/{conversation_id}/end", response_model=ConversationOut)
async def end_conversation(
    conversation_id: UUID, store: StoreDep, open_store: StoreFactoryDep, llm: LLMDep
) -> Conversation:
    """End the conversation for good: the chat becomes read-only and the summary is final."""
    conversation = await store.end_conversation(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    log.info("conversation_ended", conversation_id=str(conversation_id))
    memory_sweep.spawn(_sweep_after_end(conversation_id, open_store, llm))
    return conversation


async def _sweep_after_end(conversation_id: UUID, open_store: StoreFactory, llm: LLM) -> None:
    # Corrections still in flight are part of what the sweep groups, so give them time to land.
    await pending.wait_for_corrections(conversation_id, SUMMARY_WAIT_SECONDS)
    await memory_sweep.catch_up(open_store, llm)


@router.get("/{conversation_id}/summary", response_model=ConversationSummary)
async def get_summary(conversation_id: UUID, store: StoreDep) -> ConversationSummary:
    conversation = await store.get_conversation(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.ended_at is None:
        raise HTTPException(status_code=409, detail="Conversation has not ended")
    # Corrections still in flight get a few seconds to land; then summarise what we have.
    await pending.wait_for_corrections(conversation_id, SUMMARY_WAIT_SECONDS)
    messages = await store.list_messages(conversation_id)
    summary = build_summary(conversation, messages)
    summary.practice = practice_lines(
        conversation_id, await store.list_patterns(), await store.list_practice()
    )
    last = max((m.created_at for m in messages), default=conversation.created_at)
    swept = conversation.memory_processed_at
    summary.practice_pending = swept is None or last > swept
    return summary


async def _send(ws: WebSocket, event: dict[str, Any]) -> None:
    """Send an event, treating a send on a closed socket as a normal disconnect."""
    try:
        await ws.send_json(event)
    except RuntimeError as exc:
        raise WebSocketDisconnect() from exc


class _Connection:
    """Per-socket voice state: whether replies are spoken, and the reply being spoken now."""

    def __init__(self, ws: WebSocket, synthesizer: Synthesizer, speech: bool) -> None:
        self.ws = ws
        self.synthesizer = synthesizer
        self.speech = speech
        self.speaker: Speaker | None = None

    async def send_audio(self, event: dict[str, Any]) -> None:
        try:
            await _send(self.ws, event)
        except WebSocketDisconnect as exc:
            raise ClientGoneError() from exc

    async def stop_speaking(self) -> None:
        if self.speaker is not None:
            await self.speaker.stop()
            self.speaker = None


async def _reply(
    conn: _Connection, store: Store, llm: LLM, conversation: Conversation, started: float
) -> None:
    """Stream the agent's next reply to the client, then save it. Spoken too, if speech is on.

    `started` is when the turn began (the learner's message arrived), for latency logs.
    """
    ws = conn.ws
    history = await store.list_messages(conversation.id)
    system = build_system_prompt(
        conversation.scenario,
        Level(conversation.level),
        Dialect(conversation.dialect),
        await store.list_targets(conversation.id),
    )
    await conn.stop_speaking()
    speaker = None
    if conn.speech:
        speaker = Speaker(
            conn.send_audio,
            conn.synthesizer,
            Dialect(conversation.dialect),
            conversation.id,
            started,
        )
        conn.speaker = speaker
    parts: list[str] = []
    try:
        async for chunk in llm.stream_reply(system, to_api_messages(history)):
            if not parts:
                log.info(
                    "reply_first_token",
                    conversation_id=str(conversation.id),
                    ms=round((perf_counter() - started) * 1000),
                )
            parts.append(chunk)
            if speaker is not None:
                speaker.feed(chunk)
            await _send(ws, {"type": "token", "text": chunk})
    except WebSocketDisconnect:
        raise
    except LLMUnavailableError as exc:
        await conn.stop_speaking()
        await _send(ws, {"type": "error", "detail": str(exc)})
        return
    except Exception:
        await conn.stop_speaking()
        log.exception("reply_failed", conversation_id=str(conversation.id))
        await _send(ws, {"type": "error", "detail": "The agent couldn't reply. Try again."})
        return

    text = "".join(parts)
    if not text.strip():
        await conn.stop_speaking()
        log.warning("reply_empty", conversation_id=str(conversation.id))
        await _send(ws, {"type": "error", "detail": "The agent sent an empty reply. Try again."})
        return

    # Another connection may have answered this turn while we were streaming (for example,
    # a page reload mid-reply). Keep the first reply and drop ours.
    if len(await store.list_messages(conversation.id)) != len(history):
        await conn.stop_speaking()
        log.warning("reply_discarded_stale", conversation_id=str(conversation.id))
        return

    if speaker is not None:
        speaker.finish()  # speaks the last sentence; audio may still be arriving after this
    message = await store.add_message(conversation.id, "assistant", text)
    log.info("reply_sent", conversation_id=str(conversation.id), reply_length=len(text))
    await _send(ws, {"type": "message_done", "id": str(message.id), "content": text})


async def _correct(
    ws: WebSocket,
    store: Store,
    llm: LLM,
    message_id: UUID,
    content: str,
    context: str | None,
    level: Level,
    input_mode: InputMode = InputMode.TEXT,
) -> None:
    """Check one learner message in the background. Never raises and never sends `error`.

    It outlives a closed socket on purpose: the result is still saved, and shows on reload.
    """
    try:
        located = await check_message(llm, content, context, level, input_mode)
        stored = StoredCorrections(corrections=located.corrections)
        await store.save_corrections(message_id, stored)
    except Exception:
        log.warning("correction_failed", message_id=str(message_id), exc_info=True)
        return
    log.info(
        "corrections_saved",
        message_id=str(message_id),
        count=len(located.corrections),
        dropped=located.dropped,
    )
    try:
        await _send(
            ws,
            {
                "type": "corrections",
                "message_id": str(message_id),
                "corrections": json.loads(stored.model_dump_json())["corrections"],
            },
        )
    except (WebSocketDisconnect, RuntimeError):
        pass  # The learner left; the saved result will show on reload.


@router.websocket("/{conversation_id}/ws")
async def chat(
    ws: WebSocket,
    conversation_id: UUID,
    store: StoreDep,
    llm: LLMDep,
    synthesizer: SynthesizerDep,
    speech: bool = False,
) -> None:
    await ws.accept()
    conversation = await store.get_conversation(conversation_id)
    if conversation is None:
        await ws.close(code=CLOSE_NOT_FOUND)
        return

    # `?speech=1` on the URL, because the opener is sent before any client frame could arrive.
    conn = _Connection(ws, synthesizer, speech)
    log.info("chat_connected", conversation_id=str(conversation_id), speech=speech)
    try:
        history = await store.list_messages(conversation_id)
        if conversation.ended_at is None and (not history or history[-1].role == "user"):
            await _reply(conn, store, llm, conversation, perf_counter())

        while True:
            raw = await ws.receive_text()
            try:
                frame = _frames.validate_json(raw)
            except ValidationError:
                await _send(ws, {"type": "error", "detail": "Message must be 1-2000 characters."})
                continue
            if isinstance(frame, SpeechToggle):
                conn.speech = frame.enabled
                if not frame.enabled:
                    await conn.stop_speaking()
                continue
            if isinstance(frame, TimingReport):
                log.info(
                    "voice_timing",
                    conversation_id=str(conversation_id),
                    release_to_audio_ms=frame.release_to_audio_ms,
                )
                continue
            started = perf_counter()
            content = normalize(frame.content.strip())
            if not content:
                await _send(ws, {"type": "error", "detail": "Message is empty."})
                continue
            # Re-read: the learner may have ended the conversation from another request.
            current = await store.get_conversation(conversation_id)
            if current is None or current.ended_at is not None:
                await _send(ws, {"type": "error", "detail": "This conversation has ended."})
                continue
            # Stop the previous reply's audio before acknowledging, so all of its frames reach
            # the client before user_message_saved (decision 11).
            await conn.stop_speaking()
            history = await store.list_messages(conversation_id)
            context = history[-1].content if history and history[-1].role == "assistant" else None
            saved = await store.add_message(
                conversation_id, "user", content, frame.input_mode, frame.audio_ms
            )
            log.info(
                "user_message",
                conversation_id=str(conversation_id),
                content_length=len(content),
                input_mode=frame.input_mode.value,
                audio_ms=frame.audio_ms,
            )
            await _send(ws, {"type": "user_message_saved", "id": str(saved.id)})
            pending.spawn(
                conversation_id,
                _correct(
                    ws,
                    store,
                    llm,
                    saved.id,
                    content,
                    context,
                    Level(conversation.level),
                    frame.input_mode,
                ),
            )
            await _reply(conn, store, llm, conversation, started)
    except WebSocketDisconnect:
        log.info("chat_disconnected", conversation_id=str(conversation_id))
    finally:
        await conn.stop_speaking()
