"""Speech-to-text as its own endpoint (docs/phase-5-plan.md, decision 3).

The browser uploads the recorded clip here, gets the transcript back, and sends it over the chat
WebSocket as an ordinary message with input_mode "voice". Transcription holds no conversation
state, so it is easy to retry, and the chat's turn logic stays untouched.
"""

from time import perf_counter
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel

from app.config import settings
from app.voice.base import Transcriber, VoiceUnavailableError
from app.voice.openai_voice import EXTENSIONS
from app.voice.providers import get_transcriber

log = structlog.get_logger()

router = APIRouter(prefix="/voice", tags=["voice"])

TranscriberDep = Annotated[Transcriber, Depends(get_transcriber)]


class TranscriptOut(BaseModel):
    text: str


@router.post("/transcribe", response_model=TranscriptOut)
async def transcribe(audio: UploadFile, transcriber: TranscriberDep) -> TranscriptOut:
    # "audio/webm;codecs=opus" -> "audio/webm"
    mime_type = (audio.content_type or "").split(";")[0].strip().lower()
    if mime_type not in EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Unsupported audio format: {mime_type}")
    data = await audio.read(settings.max_clip_bytes + 1)
    if len(data) > settings.max_clip_bytes:
        raise HTTPException(status_code=413, detail="Recording is too long.")
    if not data:
        raise HTTPException(status_code=422, detail="Recording is empty.")

    started = perf_counter()
    try:
        text = await transcriber.transcribe(data, mime_type)
    except VoiceUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    # Lengths and timings only: never the transcript (CLAUDE.md logging rule).
    log.info(
        "voice_transcribed",
        audio_bytes=len(data),
        mime_type=mime_type,
        stt_ms=round((perf_counter() - started) * 1000),
        text_length=len(text),
    )
    if not text.strip():
        raise HTTPException(status_code=422, detail="No speech was recognised.")
    return TranscriptOut(text=text.strip())
