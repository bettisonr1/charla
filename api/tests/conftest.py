import asyncio
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from anthropic.types import MessageParam
from fastapi.testclient import TestClient

from app.llm import get_llm
from app.main import app
from app.memory import PracticeRecord, SweepResult
from app.models import Conversation, Message, MistakePattern, PatternHit
from app.schemas.conversation import InputMode
from app.schemas.correction import CorrectionReport, StoredCorrections
from app.schemas.memory import PatternAssignment, PatternInput, PatternStatus, StatusSource
from app.schemas.settings import Dialect, LearnerSettings, Level
from app.store import Store, get_store, get_store_factory
from app.voice.fake import FakeSynthesizer, FakeTranscriber
from app.voice.providers import get_synthesizer, get_transcriber


class FakeStore:
    """In-memory Store, so API tests don't need Postgres."""

    def __init__(self) -> None:
        self.conversations: dict[UUID, Conversation] = {}
        self.messages: list[Message] = []
        self.fail_saves = False
        self.settings = LearnerSettings(level=Level.B1, dialect=Dialect.NEUTRAL)
        self.patterns: dict[UUID, MistakePattern] = {}
        self.hits: list[PatternHit] = []
        # (conversation_id, pattern_id) -> row, as a PracticeRecord without the time filled in
        self.practice: dict[tuple[UUID, UUID], PracticeRecord] = {}

    async def get_settings(self) -> LearnerSettings:
        return self.settings

    async def save_settings(self, settings: LearnerSettings) -> LearnerSettings:
        self.settings = settings
        return settings

    async def create_conversation(self, scenario: str) -> Conversation:
        conversation = Conversation(
            id=uuid4(),
            scenario=scenario,
            level=self.settings.level.value,
            dialect=self.settings.dialect.value,
            created_at=datetime.now(UTC),
            ended_at=None,
        )
        self.conversations[conversation.id] = conversation
        return conversation

    async def list_conversations(self) -> list[Conversation]:
        return sorted(self.conversations.values(), key=lambda c: c.created_at, reverse=True)

    async def list_conversations_since(self, since: datetime) -> list[Conversation]:
        return [c for c in await self.list_conversations() if c.created_at >= since]

    async def list_user_messages_since(self, since: datetime) -> list[Message]:
        return [m for m in self.messages if m.role == "user" and m.created_at >= since]

    async def get_conversation(self, conversation_id: UUID) -> Conversation | None:
        return self.conversations.get(conversation_id)

    async def list_messages(self, conversation_id: UUID) -> list[Message]:
        return [m for m in self.messages if m.conversation_id == conversation_id]

    async def add_message(
        self,
        conversation_id: UUID,
        role: str,
        content: str,
        input_mode: InputMode = InputMode.TEXT,
        audio_ms: int | None = None,
    ) -> Message:
        message = Message(
            id=uuid4(),
            conversation_id=conversation_id,
            role=role,
            content=content,
            input_mode=input_mode.value,
            audio_ms=audio_ms,
            created_at=datetime.now(UTC),
        )
        self.messages.append(message)
        return message

    async def save_corrections(self, message_id: UUID, corrections: StoredCorrections) -> None:
        for m in self.messages:
            if m.id == message_id:
                m.corrections = corrections.model_dump(mode="json")

    async def end_conversation(self, conversation_id: UUID) -> Conversation | None:
        conversation = self.conversations.get(conversation_id)
        if conversation is not None and conversation.ended_at is None:
            conversation.ended_at = datetime.now(UTC)
        return conversation

    # --- learner memory ---

    def add_pattern(
        self, label: str, rule: str = "", category: str = "ser_estar"
    ) -> MistakePattern:
        pattern = MistakePattern(
            id=uuid4(),
            label=label,
            rule=rule or f"Rule for {label}.",
            category=category,
            status="active",
            status_source="rule",
            example_original="",
            example_corrected="",
            created_at=datetime.now(UTC),
        )
        self.patterns[pattern.id] = pattern
        return pattern

    async def get_messages(self, message_ids: Sequence[UUID]) -> list[Message]:
        wanted = set(message_ids)
        return [m for m in self.messages if m.id in wanted]

    async def list_patterns(self) -> list[MistakePattern]:
        return sorted(self.patterns.values(), key=lambda p: p.created_at)

    async def get_pattern(self, pattern_id: UUID) -> MistakePattern | None:
        return self.patterns.get(pattern_id)

    async def set_pattern_status(
        self, pattern_id: UUID, status: PatternStatus, source: StatusSource
    ) -> MistakePattern | None:
        pattern = self.patterns.get(pattern_id)
        if pattern is not None:
            pattern.status = status.value
            pattern.status_source = source.value
        return pattern

    async def list_pattern_hits(self) -> list[PatternHit]:
        return sorted(self.hits, key=lambda h: h.created_at)

    async def list_practice(self) -> list[PracticeRecord]:
        return [
            PracticeRecord(
                conversation_id=r.conversation_id,
                conversation_created_at=self.conversations[r.conversation_id].created_at,
                pattern_id=r.pattern_id,
                targeted=r.targeted,
                hits=r.hits,
                correct_uses=r.correct_uses,
                evidence=list(r.evidence),
            )
            for r in self.practice.values()
        ]

    async def list_unswept_conversations(self) -> list[Conversation]:
        def unswept(c: Conversation) -> bool:
            if c.memory_processed_at is None:
                return True
            return any(
                m.conversation_id == c.id and m.created_at > c.memory_processed_at
                for m in self.messages
            )

        return sorted(
            (c for c in self.conversations.values() if unswept(c)), key=lambda c: c.created_at
        )

    async def recent_targets(self, conversations: int) -> list[set[UUID]]:
        latest = (await self.list_conversations())[:conversations]
        return [
            {
                r.pattern_id
                for r in self.practice.values()
                if r.conversation_id == c.id and r.targeted
            }
            for c in latest
        ]

    async def set_targets(self, conversation_id: UUID, pattern_ids: Sequence[UUID]) -> None:
        for pattern_id in pattern_ids:
            self.practice[(conversation_id, pattern_id)] = PracticeRecord(
                conversation_id=conversation_id,
                conversation_created_at=datetime.now(UTC),
                pattern_id=pattern_id,
                targeted=True,
                hits=0,
                correct_uses=0,
            )

    async def list_targets(self, conversation_id: UUID) -> list[MistakePattern]:
        return [
            self.patterns[r.pattern_id]
            for r in self.practice.values()
            if r.conversation_id == conversation_id and r.targeted
        ]

    async def save_sweep(
        self, conversation_id: UUID, result: SweepResult, processed_at: datetime
    ) -> None:
        for draft in result.new_patterns:
            self.patterns[draft.id] = MistakePattern(
                id=draft.id,
                label=draft.label,
                rule=draft.rule,
                category=draft.category.value,
                status="active",
                status_source="rule",
                example_original="",
                example_corrected="",
                created_at=datetime.now(UTC),
            )
        done = {(h.message_id, h.correction_index) for h in self.hits}
        for h in result.hits:
            if (h.message_id, h.correction_index) in done:
                continue
            self.hits.append(
                PatternHit(
                    id=uuid4(),
                    pattern_id=h.pattern_id,
                    message_id=h.message_id,
                    correction_index=h.correction_index,
                    conversation_id=conversation_id,
                    created_at=h.created_at,
                )
            )
        for p in result.practice:
            self.practice[(conversation_id, p.pattern_id)] = PracticeRecord(
                conversation_id=conversation_id,
                conversation_created_at=datetime.now(UTC),
                pattern_id=p.pattern_id,
                targeted=p.targeted,
                hits=p.hits,
                correct_uses=p.correct_uses,
                evidence=list(p.evidence),
            )
        for pattern_id, (original, corrected) in result.examples.items():
            self.patterns[pattern_id].example_original = original
            self.patterns[pattern_id].example_corrected = corrected
        for pattern_id, (status, source) in result.statuses.items():
            self.patterns[pattern_id].status = status.value
            self.patterns[pattern_id].status_source = source.value
        self.conversations[conversation_id].memory_processed_at = processed_at


class FakeLLM:
    """Replies with canned chunks and records what it was asked."""

    def __init__(self) -> None:
        self.chunks: list[str] = ["Hola, ", "¿qué ", "tal?"]
        self.error: Exception | None = None
        self.calls: list[tuple[str, list[MessageParam]]] = []
        self.report = CorrectionReport()
        self.correct_error: Exception | None = None
        self.correct_gate: asyncio.Event | None = None  # set to hold corrections back
        self.correct_calls: list[tuple[str, str | None, Level, InputMode]] = []
        self.assignment = PatternAssignment()
        self.assign_error: Exception | None = None
        self.assign_calls: list[PatternInput] = []

    async def stream_reply(self, system: str, messages: list[MessageParam]) -> AsyncIterator[str]:
        self.calls.append((system, list(messages)))
        if self.error is not None:
            raise self.error
        for chunk in self.chunks:
            yield chunk

    async def correct(
        self,
        message: str,
        context: str | None = None,
        level: Level = Level.B1,
        input_mode: InputMode = InputMode.TEXT,
    ) -> CorrectionReport:
        self.correct_calls.append((message, context, level, input_mode))
        if self.correct_gate is not None:
            await self.correct_gate.wait()
        if self.correct_error is not None:
            raise self.correct_error
        return self.report

    async def assign_patterns(self, data: PatternInput) -> PatternAssignment:
        self.assign_calls.append(data)
        if self.assign_error is not None:
            raise self.assign_error
        return self.assignment


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def synthesizer() -> FakeSynthesizer:
    return FakeSynthesizer()


@pytest.fixture
def transcriber() -> FakeTranscriber:
    return FakeTranscriber()


@pytest.fixture
def client(
    store: FakeStore,
    llm: FakeLLM,
    synthesizer: FakeSynthesizer,
    transcriber: FakeTranscriber,
) -> Iterator[TestClient]:
    # Speech providers are always faked: no test may reach a real vendor.
    app.dependency_overrides[get_store] = lambda: store

    @asynccontextmanager
    async def open_store() -> AsyncIterator[Store]:
        yield store

    app.dependency_overrides[get_store_factory] = lambda: open_store
    app.dependency_overrides[get_llm] = lambda: llm
    app.dependency_overrides[get_synthesizer] = lambda: synthesizer
    app.dependency_overrides[get_transcriber] = lambda: transcriber
    yield TestClient(app)
    app.dependency_overrides.clear()
