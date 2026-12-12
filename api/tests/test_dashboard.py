from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.dashboard import build_dashboard, window_start
from app.models import Conversation, Message
from app.schemas.correction import ErrorCategory, LocatedCorrection, StoredCorrections
from tests.conftest import FakeStore

# A Wednesday. Its week starts Monday 2026-11-30; the window starts 7 weeks earlier, 2026-10-12.
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
MONDAY = datetime(2026, 11, 30, tzinfo=UTC)
CONVO = uuid4()


def _fix(
    original: str,
    corrected: str,
    category: ErrorCategory = ErrorCategory.SER_ESTAR,
    sentence: str = "",
) -> LocatedCorrection:
    start = sentence.find(original) if sentence else 0
    return LocatedCorrection(
        original=original,
        corrected=corrected,
        category=category,
        explanation="e",
        start=start,
        end=start + len(original),
    )


def _msg(
    content: str,
    when: datetime,
    fixes: list[LocatedCorrection] | None,
    role: str = "user",
    conversation_id: UUID = CONVO,
) -> Message:
    return Message(
        id=uuid4(),
        conversation_id=conversation_id,
        role=role,
        content=content,
        corrections=None
        if fixes is None
        else StoredCorrections(corrections=fixes).model_dump(mode="json"),
        created_at=when,
    )


def _convo(when: datetime, id: UUID | None = None) -> Conversation:
    return Conversation(id=id or uuid4(), scenario="s", created_at=when, ended_at=None)


def test_empty_database() -> None:
    d = build_dashboard([], [], NOW)
    assert len(d.weeks) == 8
    assert d.weeks[-1].week_start.isoformat() == "2026-11-30"
    assert d.weeks[0].week_start.isoformat() == "2026-10-12"
    assert d.headline.this_week_rate is None
    assert d.headline.change_pct is None
    assert d.categories == [] and d.recurring == [] and d.recent == []


def test_window_start_is_monday_midnight_utc() -> None:
    assert window_start(NOW) == datetime(2026, 10, 12, tzinfo=UTC)
    # Sunday 23:59 UTC still belongs to the week that began the previous Monday.
    assert window_start(datetime(2026, 12, 6, 23, 59, tzinfo=UTC)) == datetime(
        2026, 10, 12, tzinfo=UTC
    )
    assert window_start(datetime(2026, 12, 7, 0, 0, tzinfo=UTC)) == datetime(
        2026, 10, 19, tzinfo=UTC
    )


def test_rate_is_corrections_per_100_words() -> None:
    sentence = "Yo soy cansado hoy"  # 4 words
    m = _msg(sentence, NOW, [_fix("soy", "estoy", sentence=sentence)])
    d = build_dashboard([], [m], NOW)
    assert d.headline.this_week_rate == 25.0
    assert d.headline.words_this_week == 4
    assert d.weeks[-1].corrections == 1


def test_unchecked_messages_are_excluded_from_rates_but_still_counted_as_sent() -> None:
    sentence = "Yo soy cansado hoy"
    checked = _msg(sentence, NOW, [_fix("soy", "estoy", sentence=sentence)])
    unchecked = _msg("una frase muy larga que nunca fue revisada por nadie", NOW, None)
    d = build_dashboard([], [checked, unchecked], NOW)
    assert d.headline.words_this_week == 4
    assert d.headline.this_week_rate == 25.0
    assert d.weeks[-1].messages_sent == 2


def test_assistant_messages_and_messages_outside_the_window_are_ignored() -> None:
    old = _msg("hola amigo", NOW - timedelta(weeks=9), [])
    bot = _msg("hola amigo", NOW, [], role="assistant")
    d = build_dashboard([], [old, bot], NOW)
    assert sum(w.messages_sent for w in d.weeks) == 0


def test_week_boundary() -> None:
    sunday = _msg("uno dos", MONDAY - timedelta(seconds=1), [])
    monday = _msg("uno dos tres", MONDAY, [])
    d = build_dashboard([], [sunday, monday], NOW)
    assert d.weeks[-2].words == 2
    assert d.weeks[-1].words == 3


def test_change_pct_compares_this_week_with_last() -> None:
    s = "a b c d"  # 4 words
    last = _msg(s, MONDAY - timedelta(days=3), [_fix("a", "x", sentence=s)] * 2)  # 50 per 100
    this = _msg(s, NOW, [_fix("a", "x", sentence=s)])  # 25 per 100
    d = build_dashboard([], [last, this], NOW)
    assert d.headline.last_week_rate == 50.0
    assert d.headline.this_week_rate == 25.0
    assert d.headline.change_pct == -50.0


def test_change_pct_is_none_when_last_week_was_clean() -> None:
    s = "a b c d"
    last = _msg(s, MONDAY - timedelta(days=3), [])
    this = _msg(s, NOW, [_fix("a", "x", sentence=s)])
    assert build_dashboard([], [last, this], NOW).headline.change_pct is None


def _many(n: int, when: datetime, category: ErrorCategory) -> list[Message]:
    s = "uno dos tres cuatro cinco seis siete ocho nueve diez"  # 10 words
    return [_msg(s, when, [_fix("uno", "x", category, s)]) for _ in range(n)]


def test_category_below_minimum_has_no_trend() -> None:
    d = build_dashboard([], _many(4, NOW, ErrorCategory.SPELLING), NOW)
    (cat,) = d.categories
    assert cat.total == 4
    assert cat.weekly_rates is None and cat.direction is None
    assert cat.this_week_rate == 10.0


def test_category_with_enough_data_has_weekly_rates_and_direction() -> None:
    older = MONDAY - timedelta(weeks=3)  # in the "prior" period (weeks -4..-3)
    msgs = _many(5, older, ErrorCategory.SER_ESTAR) + _many(1, NOW, ErrorCategory.SER_ESTAR)
    # Add clean words this week so the recent rate drops: 1 correction over 30 words.
    msgs += [_msg(" ".join(["w"] * 20), NOW, [])]
    (cat,) = build_dashboard([], msgs, NOW).categories
    assert cat.weekly_rates is not None and len(cat.weekly_rates) == 8
    assert cat.weekly_rates[-4] == 10.0
    assert cat.weekly_rates[-1] == round(1 / 30 * 100, 1)
    assert cat.weekly_rates[0] is None  # no words that week
    assert cat.direction == "down"


def test_direction_thresholds() -> None:
    from app.dashboard import _direction

    assert _direction(11.0, 10.0) == "flat"  # +10%
    assert _direction(9.0, 10.0) == "flat"  # -10%
    assert _direction(12.0, 10.0) == "up"
    assert _direction(8.0, 10.0) == "down"
    assert _direction(1.0, 0.0) == "up"
    assert _direction(0.0, 0.0) == "flat"
    assert _direction(None, 5.0) is None
    assert _direction(5.0, None) is None


def test_categories_ordered_by_total_with_latest_examples_first() -> None:
    s = "Yo soy cansado"
    msgs = [
        _msg(s, NOW - timedelta(minutes=i), [_fix("soy", f"estoy{i}", sentence=s)])
        for i in range(5)
    ]
    msgs.append(_msg("hola", NOW, [_fix("hola", "ola", ErrorCategory.SPELLING, "hola")]))
    d = build_dashboard([], msgs, NOW)
    assert [c.category for c in d.categories] == [ErrorCategory.SER_ESTAR, ErrorCategory.SPELLING]
    ser = d.categories[0]
    assert len(ser.examples) == 3
    assert [e.corrected for e in ser.examples] == ["estoy0", "estoy1", "estoy2"]


def test_recurring_groups_normalised_pairs_and_needs_two() -> None:
    s1, s2, s3 = "Yo soy cansado", "yo  SOY cansado hoy", "Tengo hambre"
    msgs = [
        _msg(s1, NOW - timedelta(hours=2), [_fix("soy", "estoy", sentence=s1)]),
        _msg(s2, NOW - timedelta(hours=1), [_fix("SOY", "Estoy", sentence=s2)]),
        _msg(s3, NOW, [_fix("Tengo", "Tenía", ErrorCategory.VERB_TENSE, s3)]),
    ]
    (rec,) = build_dashboard([], msgs, NOW).recurring
    assert rec.count == 2
    assert rec.corrected == "Estoy"  # the most recent wording
    assert rec.example_sentence == "yo  Estoy cansado hoy"


def test_recurring_is_capped_and_sorted_by_count() -> None:
    msgs: list[Message] = []
    for n in range(7):
        word = f"w{n}"
        for _ in range(2 + (1 if n == 6 else 0)):
            msgs.append(_msg(word, NOW, [_fix(word, f"{word}x", sentence=word)]))
    recurring = build_dashboard([], msgs, NOW).recurring
    assert len(recurring) == 5
    assert recurring[0].original == "w6" and recurring[0].count == 3


def test_recent_conversations_and_weekly_conversation_counts() -> None:
    convos = [_convo(NOW - timedelta(days=i * 3)) for i in range(7)]
    s = "Yo soy cansado"
    msgs = [_msg(s, NOW, [_fix("soy", "estoy", sentence=s)], conversation_id=convos[0].id)]
    d = build_dashboard(convos, msgs, NOW)
    assert len(d.recent) == 5
    assert d.recent[0].id == convos[0].id
    assert (d.recent[0].messages_sent, d.recent[0].corrections) == (1, 1)
    assert d.recent[1].messages_sent == 0
    assert sum(w.conversations for w in d.weeks) == 7


def test_endpoint_returns_dashboard(client: TestClient, store: FakeStore) -> None:
    response = client.get("/dashboard")
    assert response.status_code == 200
    body = response.json()
    assert body["window_weeks"] == 8 and len(body["weeks"]) == 8
    assert body["headline"]["this_week_rate"] is None


async def test_endpoint_uses_stored_data(client: TestClient, store: FakeStore) -> None:
    conversation = await store.create_conversation("pedir café")
    message = await store.add_message(conversation.id, "user", "Yo soy cansado")
    await store.save_corrections(
        message.id, StoredCorrections(corrections=[_fix("soy", "estoy", sentence="Yo soy cansado")])
    )
    body = client.get("/dashboard").json()
    assert body["headline"]["this_week_rate"] == 33.3
    assert body["recent"][0]["scenario"] == "pedir café"
    assert body["categories"][0]["category"] == "ser_estar"
