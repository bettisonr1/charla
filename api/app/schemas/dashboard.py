"""Response shape for `GET /dashboard`."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.conversation import SummaryExample
from app.schemas.correction import ErrorCategory
from app.schemas.settings import Level

WINDOW_WEEKS = 8

Direction = Literal["up", "down", "flat"]
PaceVerdict = Literal["slow", "a_little_slow", "just_right", "a_little_quick", "quick"]


class Headline(BaseModel):
    # Corrections per 100 words written. None when no checked words were written that week.
    this_week_rate: float | None
    last_week_rate: float | None
    # Relative change, in percent; None unless both weeks have a non-zero rate to compare.
    change_pct: float | None
    words_this_week: int


class CategoryTrend(BaseModel):
    category: ErrorCategory
    total: int  # corrections in the whole window
    this_week_rate: float | None
    # One rate per week, oldest first, None for a week with no checked words. The trend fields
    # below are None when there are too few corrections to say anything.
    weekly_rates: list[float | None] | None
    direction: Direction | None
    examples: list[SummaryExample]  # most recent first


class RecurringMistake(BaseModel):
    original: str
    corrected: str
    category: ErrorCategory
    count: int
    example_sentence: str  # the learner's most recent message containing it, fixed


class WeekStats(BaseModel):
    week_start: date  # a Monday, UTC
    conversations: int
    messages_sent: int
    corrections: int
    words: int  # words in checked messages only


class RecentConversation(BaseModel):
    id: UUID
    scenario: str
    created_at: datetime
    ended_at: datetime | None
    messages_sent: int
    corrections: int


class Pace(BaseModel):
    """Speaking pace in spoken messages (app/pace.py). Words per minute are whole numbers."""

    level: Level  # the learner's current level, which sets the target
    target_wpm: int
    just_right_low: int
    just_right_high: int
    # Last two weeks pooled. None (and no verdict) with under 30 s of timed speech in them.
    recent_wpm: int | None
    recent_speech_seconds: int
    recent_clips: int
    verdict: PaceVerdict | None
    weekly_wpm: list[int | None]  # oldest first; None for a week with under 30 s of speech


class DashboardOut(BaseModel):
    generated_at: datetime
    window_weeks: int
    headline: Headline
    categories: list[CategoryTrend]
    recurring: list[RecurringMistake]
    weeks: list[WeekStats]
    recent: list[RecentConversation]
    pace: Pace | None = None  # None until a spoken message has been timed
