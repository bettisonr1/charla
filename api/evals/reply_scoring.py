"""Pure scoring for the reply-level eval. No model calls, so it is unit-tested in CI.

Two cheap proxies for "this Spanish is pitched at level X": how long the sentences are, and how
many words are uncommon. Both are relative measures: the check is that they rise from A2 to B2, not
that any absolute value means a CEFR level. Frequency lists favour neutral/Spain text, so regional
words can look rarer than they are.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.schemas.settings import Level

# Words with a Zipf frequency below this count as uncommon (wordfreq scale: 7 is "de", 3 is rare).
RARE_ZIPF = 4.0

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)

ZipfFn = Callable[[str], float]


def sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if _WORD.search(s)]


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


@dataclass(frozen=True)
class ReplyStats:
    mean_sentence_words: float
    max_sentence_words: int
    rare_word_rate: float
    n_replies: int


def reply_stats(replies: list[str], zipf: ZipfFn) -> ReplyStats:
    lengths = [len(words(s)) for r in replies for s in sentences(r)]
    all_words = [w for r in replies for w in words(r)]
    rare = sum(zipf(w) < RARE_ZIPF for w in all_words)
    return ReplyStats(
        mean_sentence_words=sum(lengths) / len(lengths) if lengths else 0.0,
        max_sentence_words=max(lengths, default=0),
        rare_word_rate=rare / len(all_words) if all_words else 0.0,
        n_replies=len(replies),
    )


def check_levels(stats: dict[Level, ReplyStats], sentence_limits: dict[Level, int]) -> list[str]:
    """Return the problems found; an empty list means the done-when check passes.

    Mean sentence length and rare-word rate must both rise strictly with level, and no level's
    mean sentence length may exceed its profile limit.
    """
    problems: list[str] = []
    ordered = sorted(stats, key=lambda lv: list(Level).index(lv))
    for low, high in zip(ordered, ordered[1:], strict=False):
        if stats[low].mean_sentence_words >= stats[high].mean_sentence_words:
            problems.append(f"mean sentence length did not rise from {low.value} to {high.value}")
        if stats[low].rare_word_rate >= stats[high].rare_word_rate:
            problems.append(f"rare-word rate did not rise from {low.value} to {high.value}")
    for level, s in stats.items():
        if s.mean_sentence_words > sentence_limits[level]:
            problems.append(
                f"{level.value} mean sentence length {s.mean_sentence_words:.1f} is over the "
                f"limit of {sentence_limits[level]}"
            )
    return problems
