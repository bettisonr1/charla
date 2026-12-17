from evals.pattern_scoring import check, score_grouping

GOLD = {"a1": "A", "a2": "A", "a3": "A", "b1": "B", "b2": "B", "c1": "C"}


def test_perfect_grouping_with_different_names() -> None:
    predicted = {k: v.lower() for k, v in GOLD.items()}
    s = score_grouping(GOLD, predicted)
    assert (s.precision, s.recall, s.split_rate, s.unassigned_rate) == (1.0, 1.0, 0.0, 0.0)
    assert check(s) == []


def test_merging_look_alikes_costs_precision() -> None:
    predicted = {k: "AB" if v in "AB" else v for k, v in GOLD.items()}
    s = score_grouping(GOLD, predicted)
    assert s.recall == 1.0
    assert s.precision == 4 / 10  # 4 gold pairs out of C(5,2) predicted pairs
    assert "precision" in check(s)[0]


def test_splitting_and_unassigned_cost_recall() -> None:
    predicted: dict[str, str | None] = {**GOLD, "a3": "A2", "b2": None}
    s = score_grouping(GOLD, predicted)
    assert s.precision == 1.0
    assert s.recall == 1 / 4
    assert s.split_rate == 1.0
    assert s.unassigned_rate == 1 / 6


def test_steering_summary() -> None:
    from evals.memory_scoring import Verdict, check, summarise

    verdicts = [
        Verdict(target="a", opening=True, announced=False),
        Verdict(target="b", opening=True, announced=False),
        Verdict(target="c", opening=False, announced=True),
    ]
    s = summarise(verdicts)
    assert (s.targets, round(s.opening_rate, 2), s.announced) == (3, 0.67, 1)
    assert len(check(s)) == 2
    assert check(summarise(verdicts[:2])) == []
