"""Request/response shapes for the conversation endpoints and the chat WebSocket."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.correction import ErrorCategory, LocatedCorrection
from app.schemas.settings import Dialect, Level

MAX_SCENARIO_LENGTH = 500
MAX_MESSAGE_LENGTH = 2000


class InputMode(StrEnum):
    """How the learner produced a message. A voice message is a speech-to-text transcript, so its
    punctuation, accents and spelling are the transcriber's, not the learner's."""

    TEXT = "text"
    VOICE = "voice"


class ConversationCreate(BaseModel):
    scenario: str = Field(min_length=1, max_length=MAX_SCENARIO_LENGTH)


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: Literal["user", "assistant"]
    content: str
    input_mode: InputMode = InputMode.TEXT
    # None: not checked, or the check failed. []: checked and clean.
    corrections: list[LocatedCorrection] | None = None
    created_at: datetime

    @field_validator("corrections", mode="before")
    @classmethod
    def _unwrap_stored(cls, value: Any) -> Any:
        # The column holds {"corrections": [...]}; the API serves the bare list.
        if isinstance(value, dict):
            return value.get("corrections", [])
        return value


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scenario: str
    level: Level
    dialect: Dialect
    created_at: datetime
    ended_at: datetime | None = None


class TargetOut(BaseModel):
    """A mistake pattern the conversation quietly steers towards (docs/phase-7-plan.md)."""

    id: UUID
    label: str


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    targets: list[TargetOut] = Field(default_factory=list)


MAX_AUDIO_MS = 10 * 60 * 1000


class ClientMessage(BaseModel):
    """A learner message sent over the chat WebSocket. A spoken one carries its transcript as
    `content`; transcription happens before, at POST /voice/transcribe (decision 3)."""

    type: Literal["message"]
    content: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    input_mode: InputMode = InputMode.TEXT
    audio_ms: int | None = Field(default=None, ge=0, le=MAX_AUDIO_MS)


class SpeechToggle(BaseModel):
    """Turn spoken replies on or off for this connection (decision 10)."""

    type: Literal["speech"]
    enabled: bool


class TimingReport(BaseModel):
    """The client's measurement of the whole wait: mic released to first reply audio playing."""

    type: Literal["timing"]
    release_to_audio_ms: int = Field(ge=0, le=120_000)


ClientFrame = Annotated[ClientMessage | SpeechToggle | TimingReport, Field(discriminator="type")]


class SummaryExample(BaseModel):
    sentence: str  # the learner's whole message
    original: str  # the flagged fragment
    corrected: str  # the fragment, fixed
    corrected_sentence: str  # the whole message with the fix applied
    explanation: str


class SummaryGroup(BaseModel):
    category: ErrorCategory
    count: int
    examples: list[SummaryExample]


class PracticeLine(BaseModel):
    """How a targeted pattern went in this conversation, shown on the summary (decision 8)."""

    pattern_id: UUID
    label: str
    correct_uses: int
    hits: int


class ConversationSummary(BaseModel):
    conversation_id: UUID
    ended_at: datetime | None
    messages_sent: int
    total_corrections: int
    groups: list[SummaryGroup]
    practice: list[PracticeLine] = Field(default_factory=list)
    # True while the learner-memory sweep has not processed this conversation yet, so the
    # practice lines may still be missing. The client fetches the summary again later.
    practice_pending: bool = False
