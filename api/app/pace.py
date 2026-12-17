"""Speaking pace: words per minute in spoken messages, compared with a target for the learner's
level. Pure, no I/O; app/dashboard.py calls it. Definitions and evidence: docs/dashboard-plan.md,
"Speaking pace".

Pace is a speech rate in the usual fluency-research sense: words divided by the time from the
first to the last moment of voice, pauses included. Pauses count because hesitating is part of
how fast you get your meaning across. Hesitation sounds (eh, em) do not count as words.
"""

import math
from collections.abc import Sequence
from datetime import UTC, date

from app.models import Message
from app.schemas.conversation import InputMode
from app.schemas.dashboard import Pace, PaceVerdict
from app.schemas.settings import Level
from app.speech_text import spoken_words

# A comfortable pace one step above each level (the B1+1 principle). Judgment, not a standard:
# no published words-per-minute norm for Spanish learners by CEFR level was found. The anchors
# are a study of English learners describing pictures (B2 118 wpm, C1 142, native speakers 174)
# and the finding that speech rate rises with proficiency. Tune these here.
TARGET_WPM: dict[Level, int] = {Level.A2: 90, Level.B1: 110, Level.B2: 130}

# Verdict bands, as a share of the target: below 0.70 is slow, 0.70-0.85 a little slow,
# 0.85-1.15 just right, 1.15-1.35 a little quick, above that quick.
BANDS: tuple[tuple[float, PaceVerdict], ...] = (
    (0.70, "slow"),
    (0.85, "a_little_slow"),
    (1.15, "just_right"),
    (1.35, "a_little_quick"),
)
JUST_RIGHT = (0.85, 1.15)

# A clip this short says little about pace (a one-word "sí", a clipped recording).
MIN_CLIP_WORDS = 3
MIN_CLIP_MS = 1000
# Less speech than this in a period is too little for a rate, and so for a verdict.
MIN_SPEECH_MS = 30_000


class WeekIndex:
    """Maps a UTC date to its week in the dashboard window (0 = oldest), or None outside it."""

    def __init__(self, first_monday: date, weeks: int) -> None:
        self.first_monday = first_monday
        self.weeks = weeks

    def __call__(self, day: date) -> int | None:
        index = (day - self.first_monday).days // 7
        return index if 0 <= index < self.weeks else None


def clip(message: Message) -> tuple[int, int] | None:
    """(words, speech_ms) for a spoken message that can be timed, else None."""
    if message.role != "user" or message.input_mode != InputMode.VOICE.value:
        return None
    if message.speech_ms is None or message.speech_ms < MIN_CLIP_MS:
        return None  # not measured (recorded before speech_ms existed) or too short
    words = len(spoken_words(message.content))
    return (words, message.speech_ms) if words >= MIN_CLIP_WORDS else None


def words_per_minute(words: int, speech_ms: int) -> int | None:
    """Pooled rate: total words over total speaking time, so a long turn weighs more than a short
    one. None below MIN_SPEECH_MS of speech."""
    if speech_ms < MIN_SPEECH_MS:
        return None
    return round(words / (speech_ms / 60_000))


def verdict(wpm: int, target: int) -> PaceVerdict:
    ratio = wpm / target
    for upper, name in BANDS:
        if ratio < upper:
            return name
    return "quick"


def build_pace(
    messages: Sequence[Message],
    week_index: WeekIndex,
    weeks: int,
    level: Level,
) -> Pace | None:
    """Weekly pace for the window, and a verdict on the last two weeks. None when no spoken
    message in the window could be timed."""
    words = [0] * weeks
    speech = [0] * weeks
    clips = [0] * weeks
    for m in messages:
        measured = clip(m)
        if measured is None:
            continue
        i = week_index(m.created_at.astimezone(UTC).date())
        if i is None:
            continue
        words[i] += measured[0]
        speech[i] += measured[1]
        clips[i] += 1
    if sum(clips) == 0:
        return None

    target = TARGET_WPM[level]
    recent_words, recent_speech = sum(words[-2:]), sum(speech[-2:])
    recent = words_per_minute(recent_words, recent_speech)
    return Pace(
        level=level,
        target_wpm=target,
        # Whole-number edges that the verdict itself calls just right, so the range shown and
        # the verdict never disagree (rounding 76.5 down would show 76, which is "a little slow").
        just_right_low=math.ceil(target * JUST_RIGHT[0] - 1e-9),
        just_right_high=math.ceil(target * JUST_RIGHT[1] - 1e-9) - 1,
        recent_wpm=recent,
        recent_speech_seconds=round(recent_speech / 1000),
        recent_clips=sum(clips[-2:]),
        verdict=verdict(recent, target) if recent is not None else None,
        weekly_wpm=[words_per_minute(words[i], speech[i]) for i in range(weeks)],
    )
