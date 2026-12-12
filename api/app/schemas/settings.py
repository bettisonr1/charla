"""Learner settings. `Level` and `Dialect` are the single source of truth for their values."""

from enum import StrEnum

from pydantic import BaseModel


class Level(StrEnum):
    A2 = "A2"
    B1 = "B1"
    B2 = "B2"


class Dialect(StrEnum):
    NEUTRAL = "neutral"
    SPAIN = "spain"
    MEXICO = "mexico"
    ARGENTINA = "argentina"


DEFAULT_LEVEL = Level.B1
DEFAULT_DIALECT = Dialect.NEUTRAL


class LearnerSettings(BaseModel):
    level: Level
    dialect: Dialect
