"""Core tables. Deliberately small: the skeleton the first vertical slice grows from."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scenario: Mapped[str] = mapped_column(Text)
    # Snapshot of the learner's settings when the conversation was created (see LearnerSettings).
    level: Mapped[str] = mapped_column(Text, default="B1", server_default="B1")
    dialect: Mapped[str] = mapped_column(Text, default="neutral", server_default="neutral")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set when the learner ends the conversation; it is read-only from then on.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set once the learner-memory sweep has grouped this conversation's corrections into
    # patterns (app/memory.py). Null means "not processed yet", so the sweep retries it.
    memory_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    messages: Mapped[list["Message"]] = relationship(back_populates="conversation")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(Text)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text)
    # "text" or "voice" (app.schemas.conversation.InputMode). A voice message's content is a
    # speech-to-text transcript; corrections and the dashboard treat it differently.
    input_mode: Mapped[str] = mapped_column(Text, default="text", server_default="text")
    # Length of the recording, for voice messages. The audio itself is never stored (decision 12),
    # so this is the only way to compute speaking pace later.
    audio_ms: Mapped[int | None] = mapped_column(Integer)
    # Structured corrections for a user message (see app.schemas.correction.CorrectionReport).
    corrections: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class LearnerSettingsRow(Base):
    """The single settings row (id is always 1). Seeded by the migration."""

    __tablename__ = "learner_settings"
    __table_args__ = (CheckConstraint("id = 1", name="learner_settings_singleton"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False, default=1)
    level: Mapped[str] = mapped_column(Text, default="B1", server_default="B1")
    dialect: Mapped[str] = mapped_column(Text, default="neutral", server_default="neutral")


class MistakePattern(Base):
    """A recurring mistake, as a short teachable rule (docs/phase-7-plan.md, decision 1)."""

    __tablename__ = "mistake_patterns"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    label: Mapped[str] = mapped_column(Text)  # short, English, shown in the UI
    rule: Mapped[str] = mapped_column(Text)  # one sentence, used in the reply prompt
    category: Mapped[str] = mapped_column(Text)  # ErrorCategory value
    status: Mapped[str] = mapped_column(Text, default="active", server_default="active")
    status_source: Mapped[str] = mapped_column(Text, default="rule", server_default="rule")
    # The latest learner fragment and its fix, so the prompt and the UI have an example to hand.
    example_original: Mapped[str] = mapped_column(Text, default="", server_default="")
    example_corrected: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PatternHit(Base):
    """One stored correction assigned to a pattern."""

    __tablename__ = "pattern_hits"
    __table_args__ = (UniqueConstraint("message_id", "correction_index"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    pattern_id: Mapped[UUID] = mapped_column(ForeignKey("mistake_patterns.id", ondelete="CASCADE"))
    message_id: Mapped[UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    # Position in the message's StoredCorrections list, which is written once and never edited.
    correction_index: Mapped[int] = mapped_column(Integer)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    # When the mistake was made (the message's time), for recency weighting.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PatternPractice(Base):
    """How a pattern fared in one conversation. Rows for targeted patterns are written when the
    conversation is created; the sweep fills in hits and correct uses."""

    __tablename__ = "pattern_practice"

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    pattern_id: Mapped[UUID] = mapped_column(
        ForeignKey("mistake_patterns.id", ondelete="CASCADE"), primary_key=True
    )
    targeted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    hits: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    correct_uses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The learner's sentences quoted as evidence of correct use (decision 6).
    evidence: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
