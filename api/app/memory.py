"""Learner memory: pure logic, no I/O (docs/phase-7-plan.md).

The sweep (`app/memory_sweep.py`) loads rows, calls the model and saves; everything it decides
happens here, so it is unit-testable without Postgres or a model.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import structlog

from app.corrections import normalize
from app.models import Conversation, Message, MistakePattern, PatternHit
from app.schemas.conversation import PracticeLine
from app.schemas.correction import ErrorCategory, LocatedCorrection, StoredCorrections
from app.schemas.memory import (
    KnownPattern,
    NewCorrection,
    PatternAssignment,
    PatternInput,
    PatternOut,
    PatternStage,
    PatternStatus,
    StatusSource,
)
from app.summary import make_example

log = structlog.get_logger()

# Recency weighting for choosing targets: a hit this old counts half as much as one today.
HALF_LIFE_DAYS = 14.0
MAX_TARGETS = 2
# A pattern targeted in each of this many most recent conversations sits the next one out.
REST_AFTER_CONSECUTIVE = 2
# Correct uses in this many separate conversations since the last slip make a pattern mastered.
MASTERY_CONVERSATIONS = 3
# A conversation nobody ended is swept once it has been idle this long.
IDLE_BEFORE_SWEEP = timedelta(minutes=30)
MAX_EXAMPLES = 3


@dataclass(frozen=True)
class PracticeRecord:
    """One `pattern_practice` row, with its conversation's start time for ordering."""

    conversation_id: UUID
    conversation_created_at: datetime
    pattern_id: UUID
    targeted: bool
    hits: int
    correct_uses: int
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CorrectionRef:
    message: Message
    index: int
    correction: LocatedCorrection


@dataclass(frozen=True)
class PatternDraft:
    id: UUID
    label: str
    rule: str
    category: ErrorCategory


@dataclass(frozen=True)
class HitDraft:
    pattern_id: UUID
    message_id: UUID
    correction_index: int
    created_at: datetime


@dataclass(frozen=True)
class PracticeDraft:
    pattern_id: UUID
    targeted: bool
    hits: int
    correct_uses: int
    evidence: list[str]


@dataclass
class SweepResult:
    new_patterns: list[PatternDraft] = field(default_factory=list)
    hits: list[HitDraft] = field(default_factory=list)
    practice: list[PracticeDraft] = field(default_factory=list)
    # Latest (original, corrected) per pattern touched by a hit.
    examples: dict[UUID, tuple[str, str]] = field(default_factory=dict)
    statuses: dict[UUID, tuple[PatternStatus, StatusSource]] = field(default_factory=dict)


# --- what the sweep sends the model ----------------------------------------------------------


def known(pattern: MistakePattern) -> KnownPattern:
    return KnownPattern(
        id=str(pattern.id),
        label=pattern.label,
        rule=pattern.rule,
        category=ErrorCategory(pattern.category),
    )


def conversation_corrections(messages: Sequence[Message]) -> list[CorrectionRef]:
    refs: list[CorrectionRef] = []
    for m in messages:
        if m.role != "user" or not m.corrections:
            continue
        stored = StoredCorrections.model_validate(m.corrections)
        refs.extend(CorrectionRef(m, i, c) for i, c in enumerate(stored.corrections))
    return refs


def build_pattern_input(
    patterns: Sequence[MistakePattern],
    refs: Sequence[CorrectionRef],
    targets: Sequence[MistakePattern],
    messages: Sequence[Message],
) -> tuple[PatternInput, dict[str, CorrectionRef]]:
    """The model's input, and the map from the ids it sees ("c1", ...) back to corrections."""
    by_id = {f"c{i + 1}": ref for i, ref in enumerate(refs)}
    corrections = [
        NewCorrection(
            id=cid,
            sentence=ref.message.content,
            original=ref.correction.original,
            corrected=ref.correction.corrected,
            category=ref.correction.category,
            explanation=ref.correction.explanation,
        )
        for cid, ref in by_id.items()
    ]
    return (
        PatternInput(
            patterns=[known(p) for p in patterns],
            corrections=corrections,
            targets=[known(p) for p in targets],
            learner_messages=[m.content for m in messages if m.role == "user"],
        ),
        by_id,
    )


# --- checking what the model sent back -------------------------------------------------------


def _clean(text: str) -> str:
    return " ".join(normalize(text).lower().split())


def verified_uses(quotes: Sequence[str], learner_messages: Sequence[str]) -> list[str]:
    """Keep only quotes that really are (part of) something the learner wrote, one per message.

    The model counts correct uses; the quote check stops it inventing them (decision 6).
    """
    cleaned = [_clean(m) for m in learner_messages]
    used: set[int] = set()
    kept: list[str] = []
    for quote in quotes:
        q = _clean(quote).strip(" .,;:!?¡¿\"'«»")
        if len(q) < 3:
            continue
        for i, message in enumerate(cleaned):
            if i not in used and q in message:
                used.add(i)
                kept.append(quote)
                break
    return kept


def interpret(
    assignment: PatternAssignment,
    refs_by_id: dict[str, CorrectionRef],
    patterns: Sequence[MistakePattern],
    targets: Sequence[MistakePattern],
    learner_messages: Sequence[str],
) -> tuple[list[PatternDraft], list[HitDraft], dict[UUID, list[str]]]:
    """Turn the model's answer into drafts, dropping anything that doesn't check out.

    Returns new patterns (only those some correction was assigned to), hits, and verified correct
    uses per targeted pattern.
    """
    existing = {str(p.id): p.id for p in patterns}
    drafts: dict[str, PatternDraft] = {}
    for new in assignment.new_patterns:
        if new.key in existing or new.key in drafts:
            log.warning("pattern_key_clash", key_length=len(new.key))
            continue
        drafts[new.key] = PatternDraft(uuid4(), new.label.strip(), new.rule.strip(), new.category)

    hits: list[HitDraft] = []
    used_new: set[str] = set()
    seen: set[str] = set()
    for a in assignment.assignments:
        ref = refs_by_id.get(a.correction_id)
        if ref is None or a.correction_id in seen:
            log.warning("pattern_assignment_dropped", reason="unknown_or_repeated_correction")
            continue
        if a.pattern in existing:
            pattern_id = existing[a.pattern]
        elif a.pattern in drafts:
            pattern_id = drafts[a.pattern].id
            used_new.add(a.pattern)
        else:
            log.warning("pattern_assignment_dropped", reason="unknown_pattern")
            continue
        seen.add(a.correction_id)
        hits.append(HitDraft(pattern_id, ref.message.id, ref.index, ref.message.created_at))

    target_ids = {str(t.id): t.id for t in targets}
    uses: dict[UUID, list[str]] = {}
    for report in assignment.practice:
        if report.pattern not in target_ids:
            continue
        uses[target_ids[report.pattern]] = verified_uses(report.correct_uses, learner_messages)

    new_patterns = [d for key, d in drafts.items() if key in used_new]
    return new_patterns, hits, uses


# --- status ----------------------------------------------------------------------------------


def _ordered(history: Sequence[PracticeRecord]) -> list[PracticeRecord]:
    return sorted(history, key=lambda r: r.conversation_created_at)


def clean_conversations_since_last_hit(history: Sequence[PracticeRecord]) -> int:
    """Conversations with a correct use and no slip, after the last one with a slip."""
    count = 0
    for record in _ordered(history):
        if record.hits > 0:
            count = 0
        elif record.correct_uses > 0:
            count += 1
    return count


def rule_status(history: Sequence[PracticeRecord]) -> PatternStatus:
    if clean_conversations_since_last_hit(history) >= MASTERY_CONVERSATIONS:
        return PatternStatus.MASTERED
    return PatternStatus.ACTIVE


def next_status(
    status: PatternStatus,
    source: StatusSource,
    history: Sequence[PracticeRecord],
    new_hit: bool,
) -> tuple[PatternStatus, StatusSource]:
    """The rule never overrides the learner, except that a new slip reopens a pattern they
    marked fixed. "Not a mistake" is final until they change it."""
    if source is StatusSource.LEARNER:
        if status is PatternStatus.DISMISSED or not new_hit:
            return status, source
    return rule_status(history), StatusSource.RULE


def stage(status: PatternStatus, history: Sequence[PracticeRecord]) -> PatternStage:
    if status is PatternStatus.DISMISSED:
        return PatternStage.DISMISSED
    if status is PatternStatus.MASTERED:
        return PatternStage.FIXED
    if clean_conversations_since_last_hit(history) > 0:
        return PatternStage.GETTING_THERE
    return PatternStage.WORKING_ON


def plan_sweep(
    conversation: Conversation,
    patterns: Sequence[MistakePattern],
    practice: Sequence[PracticeRecord],
    refs_by_id: dict[str, CorrectionRef],
    assignment: PatternAssignment | None,
    targets: Sequence[MistakePattern],
    learner_messages: Sequence[str],
    earlier_hits: Sequence[PatternHit] = (),
) -> SweepResult:
    """Everything the sweep writes for one conversation. `assignment` is None when there was
    nothing to ask the model (no corrections and no targets).

    `earlier_hits` are this conversation's hits from an earlier sweep (the learner came back to
    it); `refs_by_id` then holds only the corrections not yet assigned, and this sweep's practice
    rows add to what the earlier one found.
    """
    result = SweepResult()
    uses: dict[UUID, list[str]] = {}
    if assignment is not None:
        result.new_patterns, result.hits, uses = interpret(
            assignment, refs_by_id, patterns, targets, learner_messages
        )

    hits_per_pattern: dict[UUID, int] = defaultdict(int)
    for earlier in earlier_hits:
        hits_per_pattern[earlier.pattern_id] += 1
    for hit in result.hits:
        hits_per_pattern[hit.pattern_id] += 1
    # The hits are in message order, so the last one written wins as the example.
    ref_by_key = {(r.message.id, r.index): r for r in refs_by_id.values()}
    for hit in result.hits:
        c = ref_by_key[(hit.message_id, hit.correction_index)].correction
        result.examples[hit.pattern_id] = (c.original, c.corrected)

    earlier_evidence = {
        r.pattern_id: r.evidence for r in practice if r.conversation_id == conversation.id
    }
    target_ids = {t.id for t in targets}
    for pattern_id in sorted(target_ids | set(hits_per_pattern)):
        evidence = list(earlier_evidence.get(pattern_id, []))
        evidence += [q for q in uses.get(pattern_id, []) if q not in evidence]
        result.practice.append(
            PracticeDraft(
                pattern_id=pattern_id,
                targeted=pattern_id in target_ids,
                hits=hits_per_pattern.get(pattern_id, 0),
                correct_uses=len(evidence),
                evidence=evidence,
            )
        )

    # Statuses: this conversation's row replaces any earlier one for the same conversation.
    by_pattern: dict[UUID, list[PracticeRecord]] = defaultdict(list)
    for record in practice:
        if record.conversation_id != conversation.id:
            by_pattern[record.pattern_id].append(record)
    for draft in result.practice:
        by_pattern[draft.pattern_id].append(
            PracticeRecord(
                conversation_id=conversation.id,
                conversation_created_at=conversation.created_at,
                pattern_id=draft.pattern_id,
                targeted=draft.targeted,
                hits=draft.hits,
                correct_uses=draft.correct_uses,
                evidence=draft.evidence,
            )
        )
    current = {p.id: p for p in patterns}
    new_hit_ids = {h.pattern_id for h in result.hits}
    for draft in result.practice:
        pattern = current.get(draft.pattern_id)
        if pattern is None:  # new this sweep
            result.statuses[draft.pattern_id] = (
                rule_status(by_pattern[draft.pattern_id]),
                StatusSource.RULE,
            )
            continue
        result.statuses[draft.pattern_id] = next_status(
            PatternStatus(pattern.status),
            StatusSource(pattern.status_source),
            by_pattern[draft.pattern_id],
            new_hit=draft.pattern_id in new_hit_ids,
        )
    return result


# --- choosing targets ------------------------------------------------------------------------


def score(hits: Sequence[PatternHit], now: datetime) -> float:
    total = 0.0
    for hit in hits:
        age_days = max((now - hit.created_at).total_seconds() / 86400, 0.0)
        total += 0.5 ** (age_days / HALF_LIFE_DAYS)
    return total


def choose_targets(
    patterns: Sequence[MistakePattern],
    hits: Sequence[PatternHit],
    recent_targets: Sequence[set[UUID]],
    now: datetime,
) -> list[MistakePattern]:
    """Up to MAX_TARGETS active patterns for a new conversation, most pressing first.

    `recent_targets` holds the targeted pattern ids of the latest conversations, newest first. A
    pattern targeted in each of the last REST_AFTER_CONSECUTIVE sits this one out (decision 4).
    """
    by_pattern: dict[UUID, list[PatternHit]] = defaultdict(list)
    for hit in hits:
        by_pattern[hit.pattern_id].append(hit)
    latest = recent_targets[:REST_AFTER_CONSECUTIVE]
    resting: set[UUID] = (
        set.intersection(*latest) if len(latest) == REST_AFTER_CONSECUTIVE else set()
    )
    candidates = [
        (score(by_pattern[p.id], now), p)
        for p in patterns
        if p.status == PatternStatus.ACTIVE and by_pattern[p.id] and p.id not in resting
    ]
    candidates.sort(key=lambda sp: -sp[0])
    return [p for _, p in candidates[:MAX_TARGETS]]


# --- when to sweep ---------------------------------------------------------------------------


def ready_to_sweep(conversation: Conversation, messages: Sequence[Message], now: datetime) -> bool:
    """Ended conversations are swept straight away; others once they have gone quiet. A swept
    conversation that the learner came back to is swept again, for its new messages only."""
    last = max((m.created_at for m in messages), default=conversation.created_at)
    processed = conversation.memory_processed_at
    if processed is not None and last <= processed:
        return False
    if conversation.ended_at is not None:
        return True
    return now - last >= IDLE_BEFORE_SWEEP


# --- the profile screen ----------------------------------------------------------------------

_STAGE_ORDER = list(PatternStage)


def pattern_views(
    patterns: Sequence[MistakePattern],
    hits: Sequence[PatternHit],
    practice: Sequence[PracticeRecord],
    messages: dict[UUID, Message],
) -> list[PatternOut]:
    hits_by: dict[UUID, list[PatternHit]] = defaultdict(list)
    for hit in hits:
        hits_by[hit.pattern_id].append(hit)
    practice_by: dict[UUID, list[PracticeRecord]] = defaultdict(list)
    for record in practice:
        practice_by[record.pattern_id].append(record)

    views: list[PatternOut] = []
    for p in patterns:
        own = sorted(hits_by[p.id], key=lambda h: h.created_at, reverse=True)
        examples = []
        for hit in own:
            message = messages.get(hit.message_id)
            if message is None or not message.corrections:
                continue
            stored = StoredCorrections.model_validate(message.corrections).corrections
            if hit.correction_index < len(stored):
                examples.append(make_example(message, stored[hit.correction_index]))
            if len(examples) == MAX_EXAMPLES:
                break
        status = PatternStatus(p.status)
        history = practice_by[p.id]
        views.append(
            PatternOut(
                id=p.id,
                label=p.label,
                rule=p.rule,
                category=ErrorCategory(p.category),
                status=status,
                status_source=StatusSource(p.status_source),
                stage=stage(status, history),
                hits=len(own),
                last_hit_at=own[0].created_at if own else None,
                correct_uses=sum(r.correct_uses for r in history),
                correct_uses_since_last_hit=clean_conversations_since_last_hit(history),
                examples=examples,
            )
        )
    views.sort(key=lambda v: (_STAGE_ORDER.index(v.stage), -v.hits))
    return views


def practice_lines(
    conversation_id: UUID,
    patterns: Sequence[MistakePattern],
    practice: Sequence[PracticeRecord],
) -> list[PracticeLine]:
    labels = {p.id: p.label for p in patterns}
    return [
        PracticeLine(
            pattern_id=r.pattern_id,
            label=labels.get(r.pattern_id, ""),
            correct_uses=r.correct_uses,
            hits=r.hits,
        )
        for r in practice
        if r.conversation_id == conversation_id and r.targeted and r.pattern_id in labels
    ]
