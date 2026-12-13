"""Pure scoring for the Phase 5 voice spike (docs/phase-5-plan.md, step 5.0). No network, no
model calls, so it is unit-tested in CI.

The spike compares speech-to-text vendors on what matters for a learner app: whether the
transcript keeps the learner's mistakes (error preservation) and whether it invents differences
on correct speech. Both comparisons ignore what speech cannot carry: case, punctuation and accent
marks. Those are spelling choices the STT makes, not something the learner said.
"""

import json
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from evals.scoring import Case, Expected

# Hesitation sounds that verbatim STT may emit. Removed before comparing a transcript with its
# script, because the script never contains them. "este" and "pues" are fillers too, but also real
# words, so they stay: removing them could hide a real word change.
FILLERS = frozenset({"eh", "ehm", "em", "emm", "mm", "mmm", "hm", "hmm", "ah", "uh", "um", "eeh"})


# --- Folding: compare speech, not spelling -----------------------------------------------------


def _fold_char(char: str) -> str:
    """One character, folded for speech comparison. Always 0 or 1 characters long, so offsets
    in the folded text map back to the original text."""
    lower = char.lower()
    if len(lower) != 1:  # e.g. "İ"; never in Spanish, but keep the 1:1 mapping
        lower = char
    if lower == "ñ":  # a different letter, not an accented n: "año" is not "ano"
        return lower
    category = unicodedata.category(lower)
    if category.startswith("P") or category.startswith("S"):  # ¿ ¡ , . « » - etc.
        return " "
    if lower.isspace():
        return " "
    return unicodedata.normalize("NFD", lower)[0]  # á -> a, ü -> u


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """Fold `text` for speech comparison, returning the folded text and, for each folded
    character, its index in the NFC-normalised original. Whitespace runs collapse to one space
    and the result is stripped."""
    nfc = unicodedata.normalize("NFC", text)
    chars: list[str] = []
    index: list[int] = []
    for i, char in enumerate(nfc):
        folded = _fold_char(char)
        if folded == " ":
            if not chars or chars[-1] == " ":
                continue
        chars.append(folded)
        index.append(i)
    while chars and chars[-1] == " ":
        chars.pop()
        index.pop()
    return "".join(chars), index


def speech_fold(text: str) -> str:
    """Case, punctuation and accent marks removed; ñ kept; whitespace collapsed."""
    return fold_with_map(text)[0]


def words(text: str, drop_fillers: bool = False) -> list[str]:
    tokens = speech_fold(text).split()
    return [t for t in tokens if t not in FILLERS] if drop_fillers else tokens


def find_spoken(haystack: str, needle: str) -> tuple[int, int] | None:
    """Where `needle` occurs in `haystack` as whole words, compared after folding.

    Returns code-point offsets into the NFC-normalised haystack (end exclusive), or None.
    Fillers are not skipped: "soy eh muy cansado" does not contain "soy muy cansado". That is
    deliberate, since a span with a filler inside it still holds the learner's words, but the
    correction model sees the filler too.
    """
    folded_hay, index = fold_with_map(haystack)
    folded_needle = speech_fold(needle)
    if not folded_needle:
        return None
    start = 0
    while (pos := folded_hay.find(folded_needle, start)) >= 0:
        end = pos + len(folded_needle)
        before_ok = pos == 0 or folded_hay[pos - 1] == " "
        after_ok = end == len(folded_hay) or folded_hay[end] == " "
        if before_ok and after_ok:
            return index[pos], index[end - 1] + 1
        start = pos + 1
    return None


def audible(expected: Expected) -> bool:
    """False when the mistake exists only in writing (spelling, accent marks, punctuation),
    so no transcript could show it."""
    return expected.category != "spelling" and speech_fold(expected.original) != speech_fold(
        expected.corrected
    )


# --- Word error rate ------------------------------------------------------------------------


def edit_distance(reference: list[str], hypothesis: list[str]) -> int:
    """Word-level Levenshtein distance (substitutions, insertions, deletions)."""
    previous = list(range(len(hypothesis) + 1))
    for i, ref_word in enumerate(reference, start=1):
        current = [i]
        for j, hyp_word in enumerate(hypothesis, start=1):
            current.append(
                min(
                    previous[j] + 1,  # deletion
                    current[j - 1] + 1,  # insertion
                    previous[j - 1] + (ref_word != hyp_word),  # substitution or match
                )
            )
        previous = current
    return previous[-1]


def word_errors(script: str, transcript: str) -> tuple[int, int]:
    """(word edits, reference words) after folding and dropping fillers from the transcript."""
    reference = words(script)
    return edit_distance(reference, words(transcript, drop_fillers=True)), len(reference)


# --- The recording manifest -----------------------------------------------------------------


class ClipKind(StrEnum):
    ERROR = "error"  # a scripted sentence with known, audible mistakes
    CLEAN = "clean"  # a scripted sentence with no mistakes
    SPONTANEOUS = "spontaneous"  # an unscripted answer, scored by reading the transcripts


@dataclass(frozen=True)
class Clip:
    id: str
    kind: ClipKind
    script: str | None  # what to say; None for spontaneous clips
    case_id: str | None = None  # the correction-eval case this clip reads
    prompt: str | None = None  # the question a spontaneous clip answers


def parse_clip(raw: dict[str, Any]) -> Clip:
    return Clip(
        id=str(raw["id"]),
        kind=ClipKind(raw["kind"]),
        script=raw.get("script"),
        case_id=raw.get("case_id"),
        prompt=raw.get("prompt"),
    )


def clip_to_json(clip: Clip) -> str:
    raw: dict[str, Any] = {"id": clip.id, "kind": clip.kind.value}
    for key in ("script", "case_id", "prompt"):
        if (value := getattr(clip, key)) is not None:
            raw[key] = value
    return json.dumps(raw, ensure_ascii=False)


SPONTANEOUS_PROMPTS = (
    "¿Qué hiciste el fin de semana pasado?",
    "Describe tu casa o tu piso. ¿Qué te gusta y qué cambiarías?",
    "Cuéntame un viaje que recuerdes bien.",
    "¿Qué harías si tuvieras un mes libre?",
    "Explica a un amigo cómo llegar a tu casa desde la estación.",
)


def select_clips(cases: Iterable[Case], n_error: int = 25, n_clean: int = 15) -> list[Clip]:
    """Pick the scripted clips from the correction eval's dev split.

    Error cases must be fully audible (no spelling- or accent-only expectations), and are taken
    round-robin across categories so every category is covered before any repeats. Deterministic:
    the same cases always give the same manifest.
    """
    dev = sorted((c for c in cases if c.split == "dev"), key=lambda c: c.id)
    by_category: dict[str, list[Case]] = {}
    for case in dev:
        if case.expected and all(audible(e) for e in case.expected):
            by_category.setdefault(case.expected[0].category, []).append(case)
    errors: list[Case] = []
    while len(errors) < n_error and any(by_category.values()):
        for category in sorted(by_category):
            if by_category[category] and len(errors) < n_error:
                errors.append(by_category[category].pop(0))
    clean = [c for c in dev if not c.expected][:n_clean]
    clips = [Clip(f"e-{c.id}", ClipKind.ERROR, c.message, case_id=c.id) for c in errors]
    clips += [Clip(f"c-{c.id}", ClipKind.CLEAN, c.message, case_id=c.id) for c in clean]
    clips += [
        Clip(f"s-{i:02d}", ClipKind.SPONTANEOUS, None, prompt=p)
        for i, p in enumerate(SPONTANEOUS_PROMPTS, start=1)
    ]
    return clips


# --- Scoring one vendor's transcripts -------------------------------------------------------


class Preservation(StrEnum):
    PRESERVED = "preserved"  # the learner's mistake is still in the transcript
    SMOOTHED = "smoothed"  # the transcript has the corrected form instead: STT fixed the grammar
    LOST = "lost"  # neither form: misheard some other way


def preservation(transcript: str, expected: Expected) -> Preservation:
    if find_spoken(transcript, expected.original):
        return Preservation.PRESERVED
    corrected_forms = (expected.corrected, *expected.alt_corrected)
    if any(find_spoken(transcript, form) for form in corrected_forms):
        return Preservation.SMOOTHED
    return Preservation.LOST


@dataclass
class ClipResult:
    clip_id: str
    transcript: str
    latency_s: float
    error: str | None = None  # the call failed


@dataclass
class SttMetrics:
    clips: int
    failed: int
    error_items: int  # expected mistakes across error clips
    preserved: float  # share of expected mistakes still in the transcript
    smoothed: float  # share the STT turned into the corrected form
    lost: float
    clean_clips: int
    invented: float  # share of clean clips whose transcript differs from the script by a word
    wer: float  # word error rate over all scripted clips, fillers ignored
    latency_p50: float
    latency_p90: float
    outcomes: dict[str, str] = field(default_factory=dict)  # error clip id -> outcomes


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, round(q * len(ordered) + 0.4999999))  # nearest-rank, as in evals.scoring
    return ordered[min(rank, len(ordered)) - 1]


def score_stt(clips: list[Clip], cases: dict[str, Case], results: list[ClipResult]) -> SttMetrics:
    by_id = {r.clip_id: r for r in results}
    counts: Counter[Preservation] = Counter()
    outcomes: dict[str, str] = {}
    invented = clean_clips = edits = ref_words = failed = 0
    latencies: list[float] = []
    for clip in clips:
        result = by_id.get(clip.id)
        if result is None:
            continue
        if result.error is not None:
            failed += 1
            continue
        latencies.append(result.latency_s)
        if clip.script is None:
            continue
        clip_edits, clip_words = word_errors(clip.script, result.transcript)
        edits += clip_edits
        ref_words += clip_words
        if clip.kind is ClipKind.CLEAN:
            clean_clips += 1
            invented += clip_edits > 0
        elif clip.kind is ClipKind.ERROR and clip.case_id in cases:
            found = [preservation(result.transcript, e) for e in cases[clip.case_id].expected]
            counts.update(found)
            outcomes[clip.id] = ", ".join(f.value for f in found)
    items = sum(counts.values())

    def share(n: int, of: int) -> float:
        return n / of if of else 0.0

    return SttMetrics(
        clips=len(latencies) + failed,
        failed=failed,
        error_items=items,
        preserved=share(counts[Preservation.PRESERVED], items),
        smoothed=share(counts[Preservation.SMOOTHED], items),
        lost=share(counts[Preservation.LOST], items),
        clean_clips=clean_clips,
        invented=share(invented, clean_clips),
        wer=share(edits, ref_words),
        latency_p50=_percentile(latencies, 0.5),
        latency_p90=_percentile(latencies, 0.9),
        outcomes=outcomes,
    )


def transcript_case(case: Case, transcript: str) -> Case:
    """The correction-eval case, re-pointed at what the STT heard.

    Each expected mistake is placed where it occurs in the transcript (compared after folding),
    using the transcript's own spelling, so `evals.scoring.score_case` can match predictions
    against it. A mistake the STT smoothed away or misheard cannot be found; it keeps its
    original text, which is then not in the message either, so it scores as a miss. That is the
    end-to-end truth: the learner made the mistake and nothing flagged it.
    """
    expected = []
    for e in case.expected:
        span = find_spoken(transcript, e.original)
        if span is not None:
            nfc = unicodedata.normalize("NFC", transcript)
            e = Expected(nfc[span[0] : span[1]], e.corrected, e.category, e.alt_corrected)
        expected.append(e)
    return Case(
        id=case.id,
        message=transcript,
        expected=tuple(expected),
        context=case.context,
        tags=case.tags,
        split=case.split,
        level=case.level,
    )
