"""Speak one agent reply: tokens in, audio frames out (docs/phase-5-plan.md, decisions 9 and 11).

Tokens go through the sentence splitter. One task synthesises the sentences one at a time, in
order: playing a sentence takes 2-4 s and synthesising it a fraction of that, so synthesis keeps
up, and order comes for free. Each sentence goes to the client as

    {"type": "audio", "seq": n, "mime": "audio/mpeg", "data": "<base64>"}

then {"type": "audio_done"}. If synthesis fails, the client gets {"type": "audio_unavailable"}
once and the reply carries on as text: speech never breaks the chat.
"""

import asyncio
import base64
from collections.abc import Awaitable, Callable
from contextlib import suppress
from time import perf_counter
from typing import Any
from uuid import UUID

import structlog

from app.schemas.settings import Dialect
from app.voice.base import Synthesizer
from app.voice.splitter import SentenceSplitter

log = structlog.get_logger()

Send = Callable[[dict[str, Any]], Awaitable[None]]


class ClientGoneError(Exception):
    """Raised by `send` when the socket has closed."""


class Speaker:
    def __init__(
        self,
        send: Send,
        synthesizer: Synthesizer,
        dialect: Dialect,
        conversation_id: UUID,
        started: float,
    ) -> None:
        """`started` is when the learner's message arrived (perf_counter), for latency logs."""
        self._send = send
        self._synthesizer = synthesizer
        self._dialect = dialect
        self._conversation_id = conversation_id
        self._started = started
        self._splitter = SentenceSplitter()
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._task = asyncio.create_task(self._run())

    def feed(self, chunk: str) -> None:
        for sentence in self._splitter.feed(chunk):
            self._queue.put_nowait(sentence)

    def finish(self) -> None:
        """The reply has finished streaming: speak what's left, then send audio_done."""
        for sentence in self._splitter.flush():
            self._queue.put_nowait(sentence)
        self._queue.put_nowait(None)

    async def stop(self) -> None:
        """Stop speaking and wait until no more audio frames can be sent. A new learner message
        calls this before it is acknowledged, so every frame of this reply precedes the ack."""
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task

    async def done(self) -> None:
        """Wait until the reply has been spoken (for tests)."""
        await self._task

    async def _run(self) -> None:
        seq = 0
        try:
            while (sentence := await self._queue.get()) is not None:
                began = perf_counter()
                try:
                    audio = await self._synthesizer.synthesize(sentence, self._dialect)
                except Exception:
                    log.warning(
                        "speech_failed",
                        conversation_id=str(self._conversation_id),
                        seq=seq,
                        exc_info=True,
                    )
                    await self._send({"type": "audio_unavailable"})
                    return
                now = perf_counter()
                log.info(
                    "speech_sentence",
                    conversation_id=str(self._conversation_id),
                    seq=seq,
                    chars=len(sentence),
                    tts_ms=round((now - began) * 1000),
                )
                if seq == 0:
                    log.info(
                        "speech_first_audio",
                        conversation_id=str(self._conversation_id),
                        ms=round((now - self._started) * 1000),
                    )
                await self._send(
                    {
                        "type": "audio",
                        "seq": seq,
                        "mime": self._synthesizer.mime_type,
                        "data": base64.b64encode(audio).decode(),
                    }
                )
                seq += 1
            await self._send({"type": "audio_done"})
        except ClientGoneError:
            pass  # the learner left; nothing to speak to
