"""Pattern-grouping eval: does the memory sweep group corrections the way a tutor would?

    uv run python -m evals.patterns --model claude-haiku-5-5 --runs 3

Feeds the hand-grouped corrections in cases/patterns.jsonl to the real model one conversation at
a time, in order, carrying the patterns forward exactly as the app does, then scores the grouping
against the gold labels (evals/pattern_scoring.py). Needs ANTHROPIC_API_KEY in api/.env, so it
never runs in CI. Exit status is 1 when a target is missed.
"""

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any
from uuid import uuid4

from app.config import settings
from app.llm import AnthropicLLM
from app.memory import build_pattern_input, conversation_corrections, interpret
from app.models import Message, MistakePattern
from app.schemas.correction import ErrorCategory, LocatedCorrection, StoredCorrections
from evals.pattern_scoring import GroupingScore, check, score_grouping

CASES = Path(__file__).parent / "cases" / "patterns.jsonl"
RESULTS = Path(__file__).parent / "results"


def load_cases() -> list[dict[str, Any]]:
    return [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]


def _message(case: dict[str, Any]) -> Message:
    start = case["message"].index(case["original"])
    correction = LocatedCorrection(
        original=case["original"],
        corrected=case["corrected"],
        category=ErrorCategory(case["category"]),
        explanation="",
        start=start,
        end=start + len(case["original"]),
    )
    return Message(
        id=uuid4(),
        role="user",
        content=case["message"],
        corrections=StoredCorrections(corrections=[correction]).model_dump(mode="json"),
        created_at=datetime.now(UTC),
    )


async def run_once(
    llm: AnthropicLLM, cases: list[dict[str, Any]]
) -> tuple[dict[str, str | None], list[MistakePattern]]:
    by_conversation: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        by_conversation[case["conversation"]].append(case)

    patterns: list[MistakePattern] = []
    predicted: dict[str, str | None] = {c["id"]: None for c in cases}
    for number in sorted(by_conversation):
        batch = by_conversation[number]
        messages = [_message(c) for c in batch]
        case_of = {m.id: c["id"] for m, c in zip(messages, batch, strict=True)}
        refs = conversation_corrections(messages)
        data, refs_by_id = build_pattern_input(patterns, refs, [], messages)
        assignment = await llm.assign_patterns(data)
        new, hits, _ = interpret(assignment, refs_by_id, patterns, [], [])
        patterns += [
            MistakePattern(id=d.id, label=d.label, rule=d.rule, category=d.category.value)
            for d in new
        ]
        for hit in hits:
            predicted[case_of[hit.message_id]] = str(hit.pattern_id)
        print(f"  conversation {number}: {len(new)} new, {len(patterns)} patterns")
    return predicted, patterns


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=settings.memory_model)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    settings.memory_model = args.model
    llm = AnthropicLLM()
    cases = load_cases()
    gold = {c["id"]: c["gold"] for c in cases}

    async def go() -> list[tuple[dict[str, str | None], list[MistakePattern]]]:
        out = []
        for run in range(args.runs):
            print(f"run {run + 1}/{args.runs}")
            out.append(await run_once(llm, cases))
        return out

    runs = asyncio.run(go())
    scores: list[GroupingScore] = [score_grouping(gold, predicted) for predicted, _ in runs]
    avg = GroupingScore(
        pairs_gold=scores[0].pairs_gold,
        pairs_predicted=round(mean(s.pairs_predicted for s in scores)),
        pairs_agreed=round(mean(s.pairs_agreed for s in scores)),
        precision=mean(s.precision for s in scores),
        recall=mean(s.recall for s in scores),
        split_rate=mean(s.split_rate for s in scores),
        unassigned_rate=mean(s.unassigned_rate for s in scores),
    )
    gold_groups = len(set(gold.values()))
    print(f"\ncases {len(cases)}, gold groups {gold_groups}")
    print(f"patterns made per run: {[len(p) for _, p in runs]}")
    print(f"precision {avg.precision:.3f}  recall {avg.recall:.3f}")
    print(f"split rate {avg.split_rate:.3f}  unassigned {avg.unassigned_rate:.3f}")
    problems = check(avg)
    print("\n" + ("PASS" if not problems else "FAIL:"))
    for p in problems:
        print(f"  - {p}")

    print("\npatterns from the last run (for skimming):")
    for pattern in runs[-1][1]:
        print(f"  [{pattern.category}] {pattern.label}: {pattern.rule}")

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}-patterns-{args.model}.json"
    out.write_text(
        json.dumps(
            {
                "model": args.model,
                "runs": args.runs,
                "date": stamp,
                "score": vars(avg),
                "per_run": [vars(s) for s in scores],
                "problems": problems,
                "patterns": [
                    [{"label": p.label, "rule": p.rule, "category": p.category} for p in pats]
                    for _, pats in runs
                ],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    print(f"\nwrote {out}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
