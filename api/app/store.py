"""Persistence for conversations, behind an interface so tests can run without Postgres."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import SessionLocal, get_session
from app.memory import PracticeRecord, SweepResult
from app.models import (
    Conversation,
    LearnerSettingsRow,
    Message,
    MistakePattern,
    PatternHit,
    PatternPractice,
)
from app.schemas.conversation import InputMode
from app.schemas.correction import StoredCorrections
from app.schemas.memory import PatternStatus, StatusSource
from app.schemas.settings import LearnerSettings

LIST_LIMIT = 50


class Store(Protocol):
    async def get_settings(self) -> LearnerSettings: ...

    async def save_settings(self, settings: LearnerSettings) -> LearnerSettings: ...

    async def create_conversation(self, scenario: str) -> Conversation:
        """Create a conversation, snapshotting the current learner settings onto it."""
        ...

    async def list_conversations(self) -> list[Conversation]:
        """Most recent first."""
        ...

    async def list_conversations_since(self, since: datetime) -> list[Conversation]:
        """Conversations created at or after `since`, most recent first, with no row cap."""
        ...

    async def list_user_messages_since(self, since: datetime) -> list[Message]:
        """The learner's messages created at or after `since`, across all conversations."""
        ...

    async def get_conversation(self, conversation_id: UUID) -> Conversation | None: ...

    async def list_messages(self, conversation_id: UUID) -> list[Message]:
        """Oldest first."""
        ...

    async def add_message(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        input_mode: InputMode = InputMode.TEXT,
        audio_ms: int | None = None,
    ) -> Message: ...

    async def save_corrections(self, message_id: UUID, corrections: StoredCorrections) -> None:
        """Write a message's corrections. Safe to call from a background task: it must not share
        the request's database session."""
        ...

    async def end_conversation(self, conversation_id: UUID) -> Conversation | None:
        """Mark the conversation ended (idempotent: the first end time is kept)."""
        ...

    # --- learner memory (docs/phase-7-plan.md) ---

    async def get_messages(self, message_ids: Sequence[UUID]) -> list[Message]: ...

    async def list_patterns(self) -> list[MistakePattern]: ...

    async def get_pattern(self, pattern_id: UUID) -> MistakePattern | None: ...

    async def set_pattern_status(
        self, pattern_id: UUID, status: PatternStatus, source: StatusSource
    ) -> MistakePattern | None: ...

    async def list_pattern_hits(self) -> list[PatternHit]:
        """Oldest first."""
        ...

    async def list_practice(self) -> list[PracticeRecord]: ...

    async def list_unswept_conversations(self) -> list[Conversation]:
        """Never swept, or with messages newer than the last sweep. Oldest first."""
        ...

    async def recent_targets(self, conversations: int) -> list[set[UUID]]:
        """Targeted pattern ids of the latest conversations, newest first (empty sets included)."""
        ...

    async def set_targets(self, conversation_id: UUID, pattern_ids: Sequence[UUID]) -> None: ...

    async def list_targets(self, conversation_id: UUID) -> list[MistakePattern]: ...

    async def save_sweep(
        self, conversation_id: UUID, result: SweepResult, processed_at: datetime
    ) -> None:
        """Write one sweep in a single transaction, and mark the conversation processed."""
        ...


class SqlStore:
    def __init__(
        self, session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        self._session = session
        self._session_factory = session_factory

    async def _settings_row(self) -> LearnerSettingsRow:
        row = await self._session.get(LearnerSettingsRow, 1, populate_existing=True)
        if row is None:  # the migration seeds it; this covers a database that skipped that
            row = LearnerSettingsRow(id=1)
            self._session.add(row)
            await self._session.flush()
        return row

    async def get_settings(self) -> LearnerSettings:
        row = await self._settings_row()
        return LearnerSettings(level=row.level, dialect=row.dialect)

    async def save_settings(self, settings: LearnerSettings) -> LearnerSettings:
        row = await self._settings_row()
        row.level = settings.level.value
        row.dialect = settings.dialect.value
        await self._session.commit()
        return settings

    async def create_conversation(self, scenario: str) -> Conversation:
        current = await self.get_settings()
        conversation = Conversation(
            scenario=scenario, level=current.level.value, dialect=current.dialect.value
        )
        self._session.add(conversation)
        await self._session.commit()
        await self._session.refresh(conversation)
        return conversation

    async def list_conversations(self) -> list[Conversation]:
        result = await self._session.scalars(
            select(Conversation).order_by(Conversation.created_at.desc()).limit(LIST_LIMIT)
        )
        return list(result)

    async def list_conversations_since(self, since: datetime) -> list[Conversation]:
        result = await self._session.scalars(
            select(Conversation)
            .where(Conversation.created_at >= since)
            .order_by(Conversation.created_at.desc())
        )
        return list(result)

    async def list_user_messages_since(self, since: datetime) -> list[Message]:
        result = await self._session.scalars(
            select(Message)
            .where(Message.role == "user", Message.created_at >= since)
            .order_by(Message.created_at, Message.id)
        )
        return list(result)

    async def get_conversation(self, conversation_id: UUID) -> Conversation | None:
        # populate_existing: the long-lived WebSocket session must see `ended_at` set elsewhere.
        return await self._session.get(Conversation, conversation_id, populate_existing=True)

    async def list_messages(self, conversation_id: UUID) -> list[Message]:
        result = await self._session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
        return list(result)

    async def add_message(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        input_mode: InputMode = InputMode.TEXT,
        audio_ms: int | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            input_mode=input_mode.value,
            audio_ms=audio_ms,
        )
        self._session.add(message)
        await self._session.commit()
        await self._session.refresh(message)
        return message

    async def save_corrections(self, message_id: UUID, corrections: StoredCorrections) -> None:
        # Its own short-lived session: this runs concurrently with the reply, and an AsyncSession
        # must not be used by two tasks at once.
        async with self._session_factory() as session:
            message = await session.get(Message, message_id)
            if message is None:
                return
            message.corrections = corrections.model_dump(mode="json")
            await session.commit()

    async def end_conversation(self, conversation_id: UUID) -> Conversation | None:
        conversation = await self.get_conversation(conversation_id)
        if conversation is not None and conversation.ended_at is None:
            conversation.ended_at = datetime.now(UTC)
            await self._session.commit()
            await self._session.refresh(conversation)
        return conversation

    async def get_messages(self, message_ids: Sequence[UUID]) -> list[Message]:
        if not message_ids:
            return []
        result = await self._session.scalars(select(Message).where(Message.id.in_(message_ids)))
        return list(result)

    async def list_patterns(self) -> list[MistakePattern]:
        result = await self._session.scalars(
            select(MistakePattern).order_by(MistakePattern.created_at, MistakePattern.id)
        )
        return list(result)

    async def get_pattern(self, pattern_id: UUID) -> MistakePattern | None:
        return await self._session.get(MistakePattern, pattern_id, populate_existing=True)

    async def set_pattern_status(
        self, pattern_id: UUID, status: PatternStatus, source: StatusSource
    ) -> MistakePattern | None:
        pattern = await self.get_pattern(pattern_id)
        if pattern is not None:
            pattern.status = status.value
            pattern.status_source = source.value
            await self._session.commit()
            await self._session.refresh(pattern)
        return pattern

    async def list_pattern_hits(self) -> list[PatternHit]:
        result = await self._session.scalars(
            select(PatternHit).order_by(PatternHit.created_at, PatternHit.id)
        )
        return list(result)

    async def list_practice(self) -> list[PracticeRecord]:
        rows = await self._session.execute(
            select(PatternPractice, Conversation.created_at).join(
                Conversation, Conversation.id == PatternPractice.conversation_id
            )
        )
        return [
            PracticeRecord(
                conversation_id=p.conversation_id,
                conversation_created_at=created_at,
                pattern_id=p.pattern_id,
                targeted=p.targeted,
                hits=p.hits,
                correct_uses=p.correct_uses,
                evidence=list(p.evidence),
            )
            for p, created_at in rows.tuples()
        ]

    async def list_unswept_conversations(self) -> list[Conversation]:
        newer_message = exists().where(
            Message.conversation_id == Conversation.id,
            Message.created_at > Conversation.memory_processed_at,
        )
        result = await self._session.scalars(
            select(Conversation)
            .where(or_(Conversation.memory_processed_at.is_(None), newer_message))
            .order_by(Conversation.created_at)
        )
        return list(result)

    async def recent_targets(self, conversations: int) -> list[set[UUID]]:
        latest = list(
            await self._session.scalars(
                select(Conversation.id)
                .order_by(Conversation.created_at.desc())
                .limit(conversations)
            )
        )
        rows = await self._session.execute(
            select(PatternPractice.conversation_id, PatternPractice.pattern_id).where(
                PatternPractice.conversation_id.in_(latest), PatternPractice.targeted
            )
        )
        targets: dict[UUID, set[UUID]] = {cid: set() for cid in latest}
        for conversation_id, pattern_id in rows.tuples():
            targets[conversation_id].add(pattern_id)
        return [targets[cid] for cid in latest]

    async def set_targets(self, conversation_id: UUID, pattern_ids: Sequence[UUID]) -> None:
        for pattern_id in pattern_ids:
            self._session.add(
                PatternPractice(
                    conversation_id=conversation_id, pattern_id=pattern_id, targeted=True
                )
            )
        await self._session.commit()

    async def list_targets(self, conversation_id: UUID) -> list[MistakePattern]:
        result = await self._session.scalars(
            select(MistakePattern)
            .join(PatternPractice, PatternPractice.pattern_id == MistakePattern.id)
            .where(
                and_(PatternPractice.conversation_id == conversation_id, PatternPractice.targeted)
            )
            .order_by(MistakePattern.created_at)
        )
        return list(result)

    async def save_sweep(
        self, conversation_id: UUID, result: SweepResult, processed_at: datetime
    ) -> None:
        session = self._session
        for draft in result.new_patterns:
            session.add(
                MistakePattern(
                    id=draft.id, label=draft.label, rule=draft.rule, category=draft.category.value
                )
            )
        await session.flush()
        if result.hits:
            await session.execute(
                insert(PatternHit)
                .values(
                    [
                        {
                            "pattern_id": h.pattern_id,
                            "message_id": h.message_id,
                            "correction_index": h.correction_index,
                            "conversation_id": conversation_id,
                            "created_at": h.created_at,
                        }
                        for h in result.hits
                    ]
                )
                .on_conflict_do_nothing(index_elements=["message_id", "correction_index"])
            )
        for p in result.practice:
            values = {
                "targeted": p.targeted,
                "hits": p.hits,
                "correct_uses": p.correct_uses,
                "evidence": p.evidence,
            }
            await session.execute(
                insert(PatternPractice)
                .values(conversation_id=conversation_id, pattern_id=p.pattern_id, **values)
                .on_conflict_do_update(
                    index_elements=["conversation_id", "pattern_id"], set_=values
                )
            )
        patterns = {
            p.id: p
            for p in await session.scalars(
                select(MistakePattern).where(
                    MistakePattern.id.in_(set(result.statuses) | set(result.examples))
                )
            )
        }
        for pattern_id, (original, corrected) in result.examples.items():
            patterns[pattern_id].example_original = original
            patterns[pattern_id].example_corrected = corrected
        for pattern_id, (status, source) in result.statuses.items():
            patterns[pattern_id].status = status.value
            patterns[pattern_id].status_source = source.value
        conversation = await session.get(Conversation, conversation_id)
        if conversation is not None:
            conversation.memory_processed_at = processed_at
        await session.commit()


StoreFactory = Callable[[], AbstractAsyncContextManager[Store]]


@asynccontextmanager
async def _open_store() -> AsyncIterator[Store]:
    async with SessionLocal() as session:
        yield SqlStore(session, SessionLocal)


def get_store_factory() -> StoreFactory:
    """For background work that outlives the request (the memory sweep): a store with its own
    database session."""
    return _open_store


async def get_store(session: Annotated[AsyncSession, Depends(get_session)]) -> Store:
    return SqlStore(session, SessionLocal)
