"""Scoring for the pattern-grouping eval (evals/patterns.py). Pure, so it is unit-tested.

Pairwise scoring: every pair of corrections is either "same pattern" or not, in the gold labels
and in the model's grouping. Precision is how many of the model's same-pattern pairs are right;
recall is how many of the gold same-pattern pairs the model found.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations

# Targets from docs/phase-7-plan.md, "Build order".
MIN_PRECISION = 0.9
MIN_RECALL = 0.8


@dataclass(frozen=True)
class GroupingScore:
    pairs_gold: int
    pairs_predicted: int
    pairs_agreed: int
    precision: float
    recall: float
    # Share of gold groups (with 2+ items) spread across more than one predicted pattern.
    split_rate: float
    # Share of corrections the model left unassigned.
    unassigned_rate: float


def score_grouping(gold: Mapping[str, str], predicted: Mapping[str, str | None]) -> GroupingScore:
    """`gold` and `predicted` map each correction id to a group; None means unassigned."""
    ids = sorted(gold)
    gold_pairs = {(a, b) for a, b in combinations(ids, 2) if gold[a] == gold[b]}
    pred_pairs = {
        (a, b)
        for a, b in combinations(ids, 2)
        if predicted.get(a) is not None and predicted.get(a) == predicted.get(b)
    }
    agreed = gold_pairs & pred_pairs

    members: dict[str, list[str]] = defaultdict(list)
    for cid in ids:
        members[gold[cid]].append(cid)
    groups = [m for m in members.values() if len(m) > 1]
    split = sum(1 for m in groups if len({predicted.get(c) for c in m}) > 1)
    unassigned = sum(1 for cid in ids if predicted.get(cid) is None)

    return GroupingScore(
        pairs_gold=len(gold_pairs),
        pairs_predicted=len(pred_pairs),
        pairs_agreed=len(agreed),
        precision=len(agreed) / len(pred_pairs) if pred_pairs else 1.0,
        recall=len(agreed) / len(gold_pairs) if gold_pairs else 1.0,
        split_rate=split / len(groups) if groups else 0.0,
        unassigned_rate=unassigned / len(ids) if ids else 0.0,
    )


def check(score: GroupingScore) -> list[str]:
    problems = []
    if score.precision < MIN_PRECISION:
        problems.append(f"precision {score.precision:.2f} < {MIN_PRECISION}")
    if score.recall < MIN_RECALL:
        problems.append(f"recall {score.recall:.2f} < {MIN_RECALL}")
    return problems
