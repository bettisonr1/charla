"""The progress dashboard. Deterministic: aggregated from stored corrections, no LLM, no I/O.

Definitions (see docs/dashboard-plan.md):
- rate = corrections per 100 words, counting only messages that were actually checked
  (`corrections` is not None), so a failed check never looks like a clean message.
- weeks start on Monday, in UTC.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.corrections import normalize
from app.models import Conversation, Message
from app.pace import WeekIndex, build_pace
from app.schemas.correction import ErrorCategory, LocatedCorrection, StoredCorrections
from app.schemas.dashboard import (
    WINDOW_WEEKS,
    CategoryTrend,
    DashboardOut,
    Direction,
    Headline,
    RecentConversation,
    RecurringMistake,
    WeekStats,
)
from app.schemas.settings import DEFAULT_LEVEL, Level
from app.summary import make_example

# A category needs at least this many corrections in the window before we show a trend.
MIN_CORRECTIONS_FOR_TREND = 5
# The rate must move by more than this fraction between periods to count as up or down.
FLAT_THRESHOLD = 0.15
MAX_RECURRING = 5
MAX_EXAMPLES = 3
RECENT_CONVERSATIONS = 5


def window_start(now: datetime) -> datetime:
    """Midnight UTC on the Monday of the oldest week in the window."""
    today = now.astimezone(UTC).date()
    this_monday = today - timedelta(days=today.weekday())
    first = this_monday - timedelta(weeks=WINDOW_WEEKS - 1)
    return datetime(first.year, first.month, first.day, tzinfo=UTC)


def _rate(corrections: int, words: int) -> float | None:
    return round(corrections / words * 100, 1) if words > 0 else None


def _direction(recent: float | None, prior: float | None) -> Direction | None:
    if recent is None or prior is None:
        return None
    if prior == 0:
        return "up" if recent > 0 else "flat"
    change = (recent - prior) / prior
    if change > FLAT_THRESHOLD:
        return "up"
    if change < -FLAT_THRESHOLD:
        return "down"
    return "flat"


def _pair_key(c: LocatedCorrection) -> tuple[str, str]:
    def clean(text: str) -> str:
        return " ".join(normalize(text).lower().split())

    return clean(c.original), clean(c.corrected)


def build_dashboard(
    conversations: Sequence[Conversation],
    messages: Sequence[Message],
    now: datetime,
    level: Level = DEFAULT_LEVEL,
) -> DashboardOut:
    """`level` is the learner's current level; it sets the speaking-pace target."""
    start = window_start(now)
    week_starts: list[date] = [(start + timedelta(weeks=i)).date() for i in range(WINDOW_WEEKS)]

    def week_index(moment: datetime) -> int | None:
        index = (moment.astimezone(UTC).date() - week_starts[0]).days // 7
        return index if 0 <= index < WINDOW_WEEKS else None

    conversations_per_week = [0] * WINDOW_WEEKS
    for conversation in conversations:
        i = week_index(conversation.created_at)
        if i is not None:
            conversations_per_week[i] += 1

    messages_sent = [0] * WINDOW_WEEKS
    words = [0] * WINDOW_WEEKS
    corrections_per_week = [0] * WINDOW_WEEKS
    category_weekly: dict[ErrorCategory, list[int]] = defaultdict(lambda: [0] * WINDOW_WEEKS)
    category_examples: dict[ErrorCategory, list[tuple[datetime, LocatedCorrection, Message]]] = (
        defaultdict(list)
    )
    pair_hits: dict[tuple[str, str], list[tuple[datetime, LocatedCorrection, Message]]] = (
        defaultdict(list)
    )
    per_conversation_sent: dict[object, int] = defaultdict(int)
    per_conversation_corrections: dict[object, int] = defaultdict(int)

    for m in sorted(messages, key=lambda m: m.created_at):
        if m.role != "user":
            continue
        i = week_index(m.created_at)
        if i is None:
            continue
        messages_sent[i] += 1
        per_conversation_sent[m.conversation_id] += 1
        if m.corrections is None:
            continue  # not checked, or the check failed: leave it out of rates
        words[i] += len(m.content.split())
        found = StoredCorrections.model_validate(m.corrections).corrections
        corrections_per_week[i] += len(found)
        per_conversation_corrections[m.conversation_id] += len(found)
        for c in found:
            category_weekly[c.category][i] += 1
            category_examples[c.category].append((m.created_at, c, m))
            pair_hits[_pair_key(c)].append((m.created_at, c, m))

    def pooled_rate(counts: list[int], weeks: slice) -> float | None:
        return _rate(sum(counts[weeks]), sum(words[weeks]))

    categories: list[CategoryTrend] = []
    for category, counts in category_weekly.items():
        total = sum(counts)
        enough = total >= MIN_CORRECTIONS_FOR_TREND
        categories.append(
            CategoryTrend(
                category=category,
                total=total,
                this_week_rate=_rate(counts[-1], words[-1]),
                weekly_rates=[_rate(counts[i], words[i]) for i in range(WINDOW_WEEKS)]
                if enough
                else None,
                direction=_direction(
                    pooled_rate(counts, slice(-2, None)), pooled_rate(counts, slice(-4, -2))
                )
                if enough
                else None,
                examples=[
                    make_example(m, c)
                    for _, c, m in reversed(category_examples[category][-MAX_EXAMPLES:])
                ],
            )
        )
    categories.sort(key=lambda t: -t.total)

    recurring: list[RecurringMistake] = []
    for hits in sorted(pair_hits.values(), key=lambda h: -len(h)):
        if len(hits) < 2 or len(recurring) == MAX_RECURRING:
            break
        _, latest_correction, latest_message = hits[-1]
        recurring.append(
            RecurringMistake(
                original=latest_correction.original,
                corrected=latest_correction.corrected,
                category=latest_correction.category,
                count=len(hits),
                example_sentence=make_example(latest_message, latest_correction).corrected_sentence,
            )
        )

    this_rate = _rate(corrections_per_week[-1], words[-1])
    last_rate = _rate(corrections_per_week[-2], words[-2])
    change = (
        round((this_rate - last_rate) / last_rate * 100, 1)
        if this_rate is not None and last_rate
        else None
    )

    recent = [
        RecentConversation(
            id=c.id,
            scenario=c.scenario,
            created_at=c.created_at,
            ended_at=c.ended_at,
            messages_sent=per_conversation_sent.get(c.id, 0),
            corrections=per_conversation_corrections.get(c.id, 0),
        )
        for c in sorted(conversations, key=lambda c: c.created_at, reverse=True)[
            :RECENT_CONVERSATIONS
        ]
    ]

    return DashboardOut(
        generated_at=now,
        window_weeks=WINDOW_WEEKS,
        headline=Headline(
            this_week_rate=this_rate,
            last_week_rate=last_rate,
            change_pct=change,
            words_this_week=words[-1],
        ),
        categories=categories,
        recurring=recurring,
        weeks=[
            WeekStats(
                week_start=week_starts[i],
                conversations=conversations_per_week[i],
                messages_sent=messages_sent[i],
                corrections=corrections_per_week[i],
                words=words[i],
            )
            for i in range(WINDOW_WEEKS)
        ],
        recent=recent,
        pace=build_pace(messages, WeekIndex(week_starts[0], WINDOW_WEEKS), WINDOW_WEEKS, level),
    )
