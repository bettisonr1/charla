"""Core tables. Deliberately small: the skeleton the first vertical slice grows from."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, SmallInteger, Text, func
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
    # From the first to the last moment of voice in the recording, measured in the browser. It
    # leaves out the silence while the mic button is held before and after speaking, which would
    # otherwise make every speaking pace look slow. None for typed messages and when no voice was
    # detected.
    speech_ms: Mapped[int | None] = mapped_column(Integer)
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
