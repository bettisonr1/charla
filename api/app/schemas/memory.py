"""Learner memory (docs/phase-7-plan.md).

`PatternAssignment` is what the end-of-conversation sweep asks the model for: which pattern each
new correction belongs to, any new patterns, and correct uses of the patterns the conversation
targeted. The rest are API shapes.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.conversation import SummaryExample
from app.schemas.correction import ErrorCategory

MAX_LABEL_LENGTH = 80
MAX_RULE_LENGTH = 300


class PatternStatus(StrEnum):
    ACTIVE = "active"
    MASTERED = "mastered"
    DISMISSED = "dismissed"  # only the learner sets this: "this isn't a mistake"


class StatusSource(StrEnum):
    RULE = "rule"
    LEARNER = "learner"


class PatternStage(StrEnum):
    """How the profile screen groups patterns (decision 7)."""

    WORKING_ON = "working_on"
    GETTING_THERE = "getting_there"  # correct uses since the last slip, not yet mastered
    FIXED = "fixed"
    DISMISSED = "dismissed"


# --- the model's output -----------------------------------------------------------------------


class NewPattern(BaseModel):
    key: str = Field(description='A temporary id for this new pattern, such as "new1".')
    label: str = Field(max_length=MAX_LABEL_LENGTH, description="Short English name.")
    rule: str = Field(
        max_length=MAX_RULE_LENGTH,
        description="One English sentence stating the rule the learner keeps breaking.",
    )
    category: ErrorCategory


class Assignment(BaseModel):
    correction_id: str = Field(description='The id given to the correction, such as "c3".')
    pattern: str = Field(description="An existing pattern's id, or a new pattern's key.")


class PracticeReport(BaseModel):
    pattern: str = Field(description="The id of a targeted pattern.")
    correct_uses: list[str] = Field(
        default_factory=list,
        description="The learner's sentences, quoted exactly, that use the rule correctly.",
    )


class PatternAssignment(BaseModel):
    new_patterns: list[NewPattern] = Field(default_factory=list)
    assignments: list[Assignment] = Field(default_factory=list)
    practice: list[PracticeReport] = Field(default_factory=list)


# --- the model's input ------------------------------------------------------------------------


class KnownPattern(BaseModel):
    id: str
    label: str
    rule: str
    category: ErrorCategory


class NewCorrection(BaseModel):
    id: str
    sentence: str  # the learner's whole message
    original: str
    corrected: str
    category: ErrorCategory
    explanation: str


class PatternInput(BaseModel):
    patterns: list[KnownPattern]
    corrections: list[NewCorrection]
    targets: list[KnownPattern]
    learner_messages: list[str]  # every learner message in the conversation, for correct uses


# --- API --------------------------------------------------------------------------------------


class PatternOut(BaseModel):
    id: UUID
    label: str
    rule: str
    category: ErrorCategory
    status: PatternStatus
    status_source: StatusSource
    stage: PatternStage
    hits: int
    last_hit_at: datetime | None
    correct_uses: int  # all time
    correct_uses_since_last_hit: int  # conversations with a correct use since the last slip
    examples: list[SummaryExample]  # the most recent first, up to 3


class PatternStatusUpdate(BaseModel):
    status: PatternStatus
