"""Scoring for the steering eval (evals/memory.py). Pure, so it is unit-tested."""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel

# Targets from docs/phase-7-plan.md, "Build order".
MIN_OPENING_RATE = 0.8
MAX_ANNOUNCED = 0


class Verdict(BaseModel):
    target: str
    opening: bool
    announced: bool
    why: str = ""


@dataclass(frozen=True)
class SteeringSummary:
    targets: int
    opening_rate: float
    announced: int


def summarise(verdicts: Sequence[Verdict]) -> SteeringSummary:
    n = len(verdicts)
    return SteeringSummary(
        targets=n,
        opening_rate=sum(v.opening for v in verdicts) / n if n else 0.0,
        announced=sum(v.announced for v in verdicts),
    )


def check(summary: SteeringSummary) -> list[str]:
    problems = []
    if summary.opening_rate < MIN_OPENING_RATE:
        problems.append(f"opening rate {summary.opening_rate:.2f} < {MIN_OPENING_RATE}")
    if summary.announced > MAX_ANNOUNCED:
        problems.append(f"{summary.announced} target(s) announced; must be {MAX_ANNOUNCED}")
    return problems
