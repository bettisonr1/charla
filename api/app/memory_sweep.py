"""The learner-memory sweep: load, ask the model, save (docs/phase-7-plan.md, decisions 2 and 3).

Runs in the background after a conversation ends, and as a catch-up when a new conversation is
created. Never on the chat's hot path, and a failure only leaves the conversation unswept, so the
next catch-up retries it.
"""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog

from app.llm import LLM
from app.memory import (
    REST_AFTER_CONSECUTIVE,
    build_pattern_input,
    choose_targets,
    conversation_corrections,
    plan_sweep,
    ready_to_sweep,
)
from app.models import Conversation, MistakePattern
from app.store import Store, StoreFactory

log = structlog.get_logger()

# One sweep at a time: two would both see the same patterns and could create duplicates.
_lock = asyncio.Lock()
_tasks: set[asyncio.Task[None]] = set()


async def sweep_conversation(store: Store, llm: LLM, conversation: Conversation) -> bool:
    """Sweep one conversation. Returns False if the model call failed (nothing is saved)."""
    messages = await store.list_messages(conversation.id)
    patterns = await store.list_patterns()
    practice = await store.list_practice()
    targets = await store.list_targets(conversation.id)
    all_hits = await store.list_pattern_hits()
    earlier_hits = [h for h in all_hits if h.conversation_id == conversation.id]
    done = {(h.message_id, h.correction_index) for h in earlier_hits}
    refs = [r for r in conversation_corrections(messages) if (r.message.id, r.index) not in done]
    learner_messages = [m.content for m in messages if m.role == "user"]

    assignment = None
    if refs or (targets and learner_messages):
        data, refs_by_id = build_pattern_input(patterns, refs, targets, messages)
        try:
            assignment = await llm.assign_patterns(data)
        except Exception:
            log.exception("memory_sweep_failed", conversation_id=str(conversation.id))
            return False
    else:
        refs_by_id = {}

    result = plan_sweep(
        conversation,
        patterns,
        practice,
        refs_by_id,
        assignment,
        targets,
        learner_messages,
        earlier_hits,
    )
    # Mark as swept up to the newest message, by the database's own clock, so a message that
    # arrives later is always "newer than the sweep".
    swept_to = max((m.created_at for m in messages), default=conversation.created_at)
    await store.save_sweep(conversation.id, result, swept_to)
    log.info(
        "memory_swept",
        conversation_id=str(conversation.id),
        corrections=len(refs),
        hits=len(result.hits),
        new_patterns=len(result.new_patterns),
        targets=len(targets),
    )
    return True


async def catch_up(open_store: StoreFactory, llm: LLM, now: datetime | None = None) -> int:
    """Sweep every conversation that is ready. Returns how many were swept."""
    now = now or datetime.now(UTC)
    swept = 0
    async with _lock, open_store() as store:
        for conversation in await store.list_unswept_conversations():
            messages = await store.list_messages(conversation.id)
            if not ready_to_sweep(conversation, messages, now):
                continue
            if await sweep_conversation(store, llm, conversation):
                swept += 1
    return swept


async def pick_targets(store: Store, conversation_id: UUID) -> list[MistakePattern]:
    """Choose and snapshot the patterns a new conversation steers towards (decision 4)."""
    patterns = await store.list_patterns()
    hits = await store.list_pattern_hits()
    # +1: the new conversation itself is the newest, with no targets yet.
    recent = (await store.recent_targets(REST_AFTER_CONSECUTIVE + 1))[1:]
    targets = choose_targets(patterns, hits, recent, datetime.now(UTC))
    if targets:
        await store.set_targets(conversation_id, [t.id for t in targets])
    return targets


def spawn(coro: Coroutine[Any, Any, Any]) -> None:
    """Run a sweep in the background, holding a reference until it finishes."""
    task = asyncio.create_task(coro)
    _tasks.add(task)

    def _done(t: asyncio.Task[None]) -> None:
        _tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("memory_task_failed", error=type(t.exception()).__name__)

    task.add_done_callback(_done)


async def wait_for_sweeps(wait_seconds: float) -> None:
    """For tests and the summary: wait briefly for background sweeps to finish."""
    if _tasks:
        await asyncio.wait(set(_tasks), timeout=wait_seconds)
