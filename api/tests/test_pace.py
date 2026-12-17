"""Speaking pace on the dashboard (app/pace.py)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.dashboard import build_dashboard
from app.models import Message
from app.pace import TARGET_WPM, verdict, words_per_minute
from app.schemas.conversation import InputMode
from app.schemas.settings import Dialect, LearnerSettings, Level
from tests.conftest import FakeStore

# A Wednesday; its week starts Monday 2026-11-30 (as in test_dashboard).
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
LAST_WEEK = NOW - timedelta(days=7)


def _spoken(text: str, speech_ms: int | None, when: datetime = NOW, mode: str = "voice") -> Message:
    return Message(
        id=uuid4(),
        conversation_id=uuid4(),
        role="user",
        content=text,
        input_mode=mode,
        audio_ms=None if speech_ms is None else speech_ms + 800,
        speech_ms=speech_ms,
        corrections=None,
        created_at=when,
    )


def _words(n: int) -> str:
    return " ".join(["palabra"] * n)


def test_no_pace_without_timed_spoken_messages() -> None:
    typed = _spoken(_words(50), 30_000, mode="text")
    unmeasured = _spoken(_words(50), None)  # spoken before speech_ms existed
    assert build_dashboard([], [typed, unmeasured], NOW).pace is None


def test_pace_pools_words_over_speaking_time() -> None:
    # 60 words in 20 s (180 wpm) and 10 words in 40 s (15 wpm): 70 words in 60 s = 70 wpm.
    # Averaging the two clips' rates would say 97.5 and let a short burst count as much as a
    # long, halting turn.
    clips = [_spoken(_words(60), 20_000), _spoken(_words(10), 40_000)]
    pace = build_dashboard([], clips, NOW).pace
    assert pace is not None
    assert pace.recent_wpm == 70
    assert pace.recent_speech_seconds == 60
    assert pace.recent_clips == 2


def test_hesitation_sounds_are_not_words() -> None:
    clip = _spoken("eh " * 20 + _words(30), 30_000)
    pace = build_dashboard([], [clip], NOW).pace
    assert pace is not None and pace.recent_wpm == 60


def test_too_little_speech_gives_no_rate_or_verdict() -> None:
    pace = build_dashboard([], [_spoken(_words(40), 29_000)], NOW).pace
    assert pace is not None
    assert pace.recent_wpm is None and pace.verdict is None
    assert pace.recent_speech_seconds == 29
    assert pace.weekly_wpm[-1] is None


def test_short_clips_are_left_out() -> None:
    clips = [
        _spoken("sí claro", 40_000),  # under 3 words
        _spoken(_words(10), 900),  # under 1 s of speech
    ]
    assert build_dashboard([], clips, NOW).pace is None


def test_recent_is_the_last_two_weeks_and_weekly_rates_cover_the_window() -> None:
    clips = [
        _spoken(_words(50), 30_000, when=LAST_WEEK),  # 100 wpm
        _spoken(_words(70), 30_000),  # 140 wpm this week
        _spoken(_words(200), 60_000, when=NOW - timedelta(weeks=3)),  # older: not recent
    ]
    pace = build_dashboard([], clips, NOW).pace
    assert pace is not None
    assert pace.recent_wpm == 120  # 120 words in 60 s
    assert pace.weekly_wpm[-1] == 140
    assert pace.weekly_wpm[-2] == 100
    assert pace.weekly_wpm[-4] == 200
    assert len(pace.weekly_wpm) == 8


def test_level_sets_the_target() -> None:
    clips = [_spoken(_words(55), 30_000)]  # 110 wpm
    b1 = build_dashboard([], clips, NOW, Level.B1).pace
    b2 = build_dashboard([], clips, NOW, Level.B2).pace
    assert b1 is not None and b2 is not None
    assert (b1.target_wpm, b1.verdict) == (110, "just_right")
    assert (b2.target_wpm, b2.verdict) == (130, "a_little_slow")


@pytest.mark.parametrize("level", list(Level))
def test_the_just_right_range_shown_agrees_with_the_verdict(level: Level) -> None:
    clips = [_spoken(_words(55), 30_000)]
    pace = build_dashboard([], clips, NOW, level).pace
    assert pace is not None
    target = TARGET_WPM[level]
    assert verdict(pace.just_right_low, target) == "just_right"
    assert verdict(pace.just_right_high, target) == "just_right"
    assert verdict(pace.just_right_low - 1, target) == "a_little_slow"
    assert verdict(pace.just_right_high + 1, target) == "a_little_quick"


def test_verdict_bands_at_b1() -> None:
    target = TARGET_WPM[Level.B1]  # 110
    assert verdict(76, target) == "slow"
    assert verdict(77, target) == "a_little_slow"
    assert verdict(110, target) == "just_right"
    assert verdict(148, target) == "a_little_quick"  # 1.35 x 110 = 148.5
    assert verdict(149, target) == "quick"


def test_words_per_minute_needs_thirty_seconds() -> None:
    assert words_per_minute(50, 29_999) is None
    assert words_per_minute(50, 30_000) == 100


async def test_endpoint_uses_the_learners_level(client: TestClient, store: FakeStore) -> None:
    store.settings = LearnerSettings(level=Level.B2, dialect=Dialect.SPAIN)
    conversation = await store.create_conversation("Un mercado")
    await store.add_message(
        conversation.id,
        "user",
        _words(65),
        input_mode=InputMode.VOICE,
        speech_ms=30_000,
    )
    pace = client.get("/dashboard").json()["pace"]
    assert pace["target_wpm"] == 130
    assert pace["recent_wpm"] == 130
    assert pace["verdict"] == "just_right"
    assert (pace["just_right_low"], pace["just_right_high"]) == (111, 149)
