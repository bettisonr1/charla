"""Learner memory (docs/phase-7-plan.md): pure rules, the sweep, and the endpoints."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.memory import (
    MASTERY_CONVERSATIONS,
    PracticeRecord,
    build_pattern_input,
    choose_targets,
    conversation_corrections,
    next_status,
    ready_to_sweep,
    rule_status,
    stage,
    verified_uses,
)
from app.memory_sweep import catch_up, pick_targets, sweep_conversation
from app.models import Conversation, Message, MistakePattern, PatternHit
from app.prompts import build_system_prompt
from app.schemas.correction import ErrorCategory, LocatedCorrection, StoredCorrections
from app.schemas.memory import (
    Assignment,
    NewPattern,
    PatternAssignment,
    PatternStage,
    PatternStatus,
    PracticeReport,
    StatusSource,
)
from app.store import Store
from tests.conftest import FakeLLM, FakeStore

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


def _record(
    day: int, hits: int = 0, uses: int = 0, pattern_id: UUID | None = None
) -> PracticeRecord:
    return PracticeRecord(
        conversation_id=uuid4(),
        conversation_created_at=NOW + timedelta(days=day),
        pattern_id=pattern_id or uuid4(),
        targeted=True,
        hits=hits,
        correct_uses=uses,
    )


def _pattern(status: str = "active", source: str = "rule") -> MistakePattern:
    return MistakePattern(
        id=uuid4(),
        label="ser vs estar",
        rule="Use estar for temporary states.",
        category="ser_estar",
        status=status,
        status_source=source,
        example_original="es cansado",
        example_corrected="está cansado",
        created_at=NOW,
    )


def _hit(pattern: MistakePattern, days_ago: float) -> PatternHit:
    return PatternHit(
        id=uuid4(),
        pattern_id=pattern.id,
        message_id=uuid4(),
        correction_index=0,
        conversation_id=uuid4(),
        created_at=NOW - timedelta(days=days_ago),
    )


def _correction(original: str, corrected: str, start: int = 0) -> LocatedCorrection:
    return LocatedCorrection(
        original=original,
        corrected=corrected,
        category=ErrorCategory.SER_ESTAR,
        explanation="Estado temporal.",
        start=start,
        end=start + len(original),
    )


async def _say(
    store: FakeStore, conversation: Conversation, text: str, *corrections: LocatedCorrection
) -> Message:
    message = await store.add_message(conversation.id, "user", text)
    await store.save_corrections(message.id, StoredCorrections(corrections=list(corrections)))
    return message


@asynccontextmanager
async def _open(store: FakeStore) -> AsyncIterator[Store]:
    yield store


# --- status rule ------------------------------------------------------------------------------


def test_mastery_needs_clean_correct_uses_in_separate_conversations() -> None:
    history = [_record(0, hits=2)] + [_record(d, uses=1) for d in range(1, MASTERY_CONVERSATIONS)]
    assert rule_status(history) is PatternStatus.ACTIVE
    history.append(_record(MASTERY_CONVERSATIONS, uses=2))
    assert rule_status(history) is PatternStatus.MASTERED


def test_a_slip_resets_the_mastery_count() -> None:
    history = [
        _record(1, uses=1),
        _record(2, uses=1),
        _record(3, hits=1, uses=1),
        _record(4, uses=1),
    ]
    assert rule_status(history) is PatternStatus.ACTIVE
    assert stage(PatternStatus.ACTIVE, history) is PatternStage.GETTING_THERE


def test_history_is_ordered_by_conversation_time_not_list_order() -> None:
    history = [_record(3, uses=1), _record(2, uses=1), _record(1, uses=1), _record(0, hits=1)]
    assert rule_status(history) is PatternStatus.MASTERED


def test_conversations_without_uses_or_slips_do_not_count() -> None:
    assert stage(PatternStatus.ACTIVE, [_record(0, hits=1), _record(1)]) is PatternStage.WORKING_ON


def test_learner_dismissal_is_final() -> None:
    status = next_status(
        PatternStatus.DISMISSED, StatusSource.LEARNER, [_record(0, hits=3)], new_hit=True
    )
    assert status == (PatternStatus.DISMISSED, StatusSource.LEARNER)


def test_a_new_slip_reopens_a_pattern_the_learner_marked_fixed() -> None:
    kept = next_status(PatternStatus.MASTERED, StatusSource.LEARNER, [_record(0)], new_hit=False)
    assert kept == (PatternStatus.MASTERED, StatusSource.LEARNER)
    reopened = next_status(
        PatternStatus.MASTERED, StatusSource.LEARNER, [_record(0, hits=1)], new_hit=True
    )
    assert reopened == (PatternStatus.ACTIVE, StatusSource.RULE)


# --- evidence check ---------------------------------------------------------------------------


def test_correct_uses_must_quote_the_learner() -> None:
    messages = ["Hoy estoy muy cansado.", "Mi hermana es médica."]
    quotes = ["estoy muy cansado", "Estoy  MUY cansado.", "estoy contento", "es"]
    # The second quote matches a message already used, the third was never written, the last
    # is too short to mean anything.
    assert verified_uses(quotes, messages) == ["estoy muy cansado"]


# --- targets ----------------------------------------------------------------------------------


def test_targets_prefer_recent_frequent_patterns() -> None:
    old, recent, fixed = _pattern(), _pattern(), _pattern(status="mastered")
    hits = [_hit(old, 60), _hit(old, 61), _hit(recent, 1), _hit(fixed, 0), _hit(fixed, 0)]
    assert choose_targets([old, recent, fixed], hits, [], NOW) == [recent, old]


def test_targets_rest_after_two_conversations_in_a_row() -> None:
    a, b, c = _pattern(), _pattern(), _pattern()
    hits = [_hit(a, 0), _hit(a, 0), _hit(a, 0), _hit(b, 1), _hit(c, 2)]
    assert choose_targets([a, b, c], hits, [{a.id, b.id}, {a.id}], NOW) == [b, c]
    # Only one of the last two had it: no rest.
    assert choose_targets([a, b, c], hits, [{a.id}, set()], NOW)[0] == a


def test_patterns_without_hits_are_never_targeted() -> None:
    assert choose_targets([_pattern()], [], [], NOW) == []


def test_reply_prompt_includes_targets_as_data() -> None:
    prompt = build_system_prompt("en un bar", targets=[_pattern()])
    assert "<practice>" in prompt
    assert "Use estar for temporary states." in prompt
    assert 'they wrote "es cansado" instead of "está cansado"' in prompt
    assert "<practice>" not in build_system_prompt("en un bar")


# --- when to sweep ----------------------------------------------------------------------------


def test_ready_to_sweep() -> None:
    conversation = Conversation(id=uuid4(), created_at=NOW, ended_at=None, memory_processed_at=None)
    message = Message(id=uuid4(), created_at=NOW, role="user", content="hola")
    assert not ready_to_sweep(conversation, [message], NOW + timedelta(minutes=5))
    assert ready_to_sweep(conversation, [message], NOW + timedelta(minutes=31))
    conversation.ended_at = NOW
    assert ready_to_sweep(conversation, [message], NOW)
    conversation.memory_processed_at = NOW
    assert not ready_to_sweep(conversation, [message], NOW)
    later = Message(id=uuid4(), created_at=NOW + timedelta(minutes=1), role="user", content="y")
    assert ready_to_sweep(conversation, [message, later], NOW)


# --- the sweep --------------------------------------------------------------------------------


async def test_sweep_creates_patterns_and_assigns_to_existing_ones() -> None:
    store, llm = FakeStore(), FakeLLM()
    existing = store.add_pattern("por vs para", category="preposition")
    conversation = await store.create_conversation("en un bar")
    m1 = await _say(
        store, conversation, "Yo es cansado", _correction("es cansado", "estoy cansado", 3)
    )
    await _say(store, conversation, "Gracias por la cerveza", _correction("por", "para", 7))

    llm.assignment = PatternAssignment(
        new_patterns=[
            NewPattern(
                key="new1", label="ser vs estar", rule="Estar for states.", category="ser_estar"
            ),
            NewPattern(key="new2", label="unused", rule="Never assigned.", category="grammar"),
        ],
        assignments=[
            Assignment(correction_id="c1", pattern="new1"),
            Assignment(correction_id="c2", pattern=str(existing.id)),
            Assignment(correction_id="c9", pattern="new1"),  # unknown correction: dropped
        ],
    )
    assert await sweep_conversation(store, llm, conversation)

    sent = llm.assign_calls[0]
    assert [c.id for c in sent.corrections] == ["c1", "c2"]
    assert [p.id for p in sent.patterns] == [str(existing.id)]
    labels = sorted(p.label for p in store.patterns.values())
    assert labels == ["por vs para", "ser vs estar"]  # the unused new pattern is not saved
    assert len(store.hits) == 2
    new = next(p for p in store.patterns.values() if p.label == "ser vs estar")
    assert (new.example_original, new.example_corrected) == ("es cansado", "estoy cansado")
    assert {h.message_id for h in store.hits if h.pattern_id == new.id} == {m1.id}
    assert conversation.memory_processed_at is not None


async def test_sweep_counts_verified_correct_uses_of_targets() -> None:
    store, llm = FakeStore(), FakeLLM()
    target = store.add_pattern("ser vs estar")
    conversation = await store.create_conversation("en un bar")
    await store.set_targets(conversation.id, [target.id])
    await _say(store, conversation, "Hoy estoy muy cansado")
    llm.assignment = PatternAssignment(
        practice=[
            PracticeReport(
                pattern=str(target.id), correct_uses=["estoy muy cansado", "estoy feliz"]
            )
        ]
    )
    assert await sweep_conversation(store, llm, conversation)
    row = store.practice[(conversation.id, target.id)]
    assert (row.targeted, row.hits, row.correct_uses) == (True, 0, 1)
    assert row.evidence == ["estoy muy cansado"]


async def test_no_corrections_and_no_targets_means_no_model_call() -> None:
    store, llm = FakeStore(), FakeLLM()
    conversation = await store.create_conversation("en un bar")
    await _say(store, conversation, "Todo bien")
    assert await sweep_conversation(store, llm, conversation)
    assert llm.assign_calls == []
    assert conversation.memory_processed_at is not None


async def test_a_failed_call_leaves_the_conversation_for_a_retry() -> None:
    store, llm = FakeStore(), FakeLLM()
    conversation = await store.create_conversation("en un bar")
    await store.end_conversation(conversation.id)
    await _say(store, conversation, "Yo es cansado", _correction("es cansado", "estoy cansado", 3))
    llm.assign_error = RuntimeError("overloaded")
    assert await catch_up(lambda: _open(store), llm) == 0
    assert conversation.memory_processed_at is None and store.hits == []

    llm.assign_error = None
    llm.assignment = PatternAssignment(
        new_patterns=[NewPattern(key="n", label="ser/estar", rule="r", category="ser_estar")],
        assignments=[Assignment(correction_id="c1", pattern="n")],
    )
    assert await catch_up(lambda: _open(store), llm) == 1
    assert len(store.hits) == 1


async def test_resweeping_only_sends_new_corrections_and_keeps_counts() -> None:
    store, llm = FakeStore(), FakeLLM()
    pattern = store.add_pattern("ser vs estar")
    conversation = await store.create_conversation("en un bar")
    await _say(store, conversation, "Yo es cansado", _correction("es cansado", "estoy cansado", 3))
    llm.assignment = PatternAssignment(
        assignments=[Assignment(correction_id="c1", pattern=str(pattern.id))]
    )
    assert await sweep_conversation(store, llm, conversation)
    await asyncio.sleep(0.001)
    await _say(store, conversation, "Ella es triste", _correction("es triste", "está triste", 5))
    assert await sweep_conversation(store, llm, conversation)
    assert [c.original for c in llm.assign_calls[1].corrections] == ["es triste"]
    assert len(store.hits) == 2
    assert store.practice[(conversation.id, pattern.id)].hits == 2


async def test_unfinished_conversations_wait_until_idle() -> None:
    store, llm = FakeStore(), FakeLLM()
    conversation = await store.create_conversation("en un bar")
    await _say(store, conversation, "Todo bien")
    assert await catch_up(lambda: _open(store), llm, datetime.now(UTC)) == 0
    later = datetime.now(UTC) + timedelta(hours=1)
    assert await catch_up(lambda: _open(store), llm, later) == 1


async def test_new_conversations_snapshot_targets() -> None:
    store = FakeStore()
    pattern = store.add_pattern("ser vs estar")
    earlier = await store.create_conversation("en un bar")
    store.hits.append(
        PatternHit(
            id=uuid4(),
            pattern_id=pattern.id,
            message_id=uuid4(),
            correction_index=0,
            conversation_id=earlier.id,
            created_at=datetime.now(UTC),
        )
    )
    conversation = await store.create_conversation("en el médico")
    assert await pick_targets(store, conversation.id) == [pattern]
    assert await store.list_targets(conversation.id) == [pattern]


def test_build_pattern_input_lists_every_learner_message() -> None:
    conversation_id = uuid4()
    messages = [
        Message(id=uuid4(), conversation_id=conversation_id, role="assistant", content="¿Qué tal?"),
        Message(
            id=uuid4(),
            conversation_id=conversation_id,
            role="user",
            content="Yo es bien",
            corrections={"corrections": [_correction("es bien", "estoy bien", 3).model_dump()]},
            created_at=NOW,
        ),
    ]
    refs = conversation_corrections(messages)
    data, by_id = build_pattern_input([], refs, [], messages)
    assert data.learner_messages == ["Yo es bien"]
    assert by_id["c1"].correction.original == "es bien"


# --- endpoints --------------------------------------------------------------------------------


def test_patterns_endpoint_and_learner_override(client: TestClient, store: FakeStore) -> None:
    pattern = store.add_pattern("ser vs estar")
    response = client.get("/memory/patterns")
    assert response.status_code == 200
    [view] = response.json()
    assert view["stage"] == "working_on" and view["hits"] == 0

    response = client.patch(f"/memory/patterns/{pattern.id}", json={"status": "dismissed"})
    assert response.status_code == 200
    assert response.json()["stage"] == "dismissed"
    assert response.json()["status_source"] == "learner"
    assert (
        client.patch(f"/memory/patterns/{uuid4()}", json={"status": "mastered"}).status_code == 404
    )
    assert (
        client.patch(f"/memory/patterns/{pattern.id}", json={"status": "nope"}).status_code == 422
    )


def test_created_conversation_targets_reach_the_reply_prompt(
    client: TestClient, store: FakeStore, llm: FakeLLM
) -> None:
    pattern = store.add_pattern("ser vs estar", rule="Use estar for temporary states.")
    store.hits.append(
        PatternHit(
            id=uuid4(),
            pattern_id=pattern.id,
            message_id=uuid4(),
            correction_index=0,
            conversation_id=uuid4(),
            created_at=datetime.now(UTC),
        )
    )
    conversation_id = client.post("/conversations", json={"scenario": "en un bar"}).json()["id"]
    detail = client.get(f"/conversations/{conversation_id}").json()
    assert detail["targets"] == [{"id": str(pattern.id), "label": "ser vs estar"}]

    with client.websocket_connect(f"/conversations/{conversation_id}/ws") as ws:
        while ws.receive_json()["type"] != "message_done":
            pass
    system, _ = llm.calls[0]
    assert "Use estar for temporary states." in system


def test_summary_reports_practice_after_the_sweep(client: TestClient, store: FakeStore) -> None:
    pattern = store.add_pattern("ser vs estar")
    conversation = asyncio.run(store.create_conversation("en un bar"))
    asyncio.run(store.set_targets(conversation.id, [pattern.id]))
    client.post(f"/conversations/{conversation.id}/end")
    summary = client.get(f"/conversations/{conversation.id}/summary").json()
    assert summary["practice"] == [
        {"pattern_id": str(pattern.id), "label": "ser vs estar", "correct_uses": 0, "hits": 0}
    ]
