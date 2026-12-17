"""Comparing text the way it sounds. Shared by the voice-mode correction filter and the voice evals.

Speech carries no case, punctuation or accent marks: a transcript's spelling of those is the
speech-to-text model's choice, not the learner's. Folding removes them so two texts can be compared
on what was actually said. The letter ñ is kept: "año" and "ano" are different words.
"""

import unicodedata


def _fold_char(char: str) -> str:
    """One character, folded. Always 0 or 1 characters long, so offsets map back to the original."""
    lower = char.lower()
    if len(lower) != 1:  # e.g. "İ"; never in Spanish, but keep the 1:1 mapping
        lower = char
    if lower == "ñ":
        return lower
    category = unicodedata.category(lower)
    if category.startswith("P") or category.startswith("S") or lower.isspace():  # ¿ ¡ , . « »
        return " "
    return unicodedata.normalize("NFD", lower)[0]  # á -> a, ü -> u


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """Fold `text`, returning the folded text and, for each folded character, its index in the
    NFC-normalised original. Whitespace runs collapse to one space; the result is stripped."""
    nfc = unicodedata.normalize("NFC", text)
    chars: list[str] = []
    index: list[int] = []
    for i, char in enumerate(nfc):
        folded = _fold_char(char)
        if folded == " " and (not chars or chars[-1] == " "):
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


# Hesitation sounds a verbatim transcript may contain. They are not words the learner chose, so
# they are left out of word counts (speaking pace) and transcript comparisons (the voice spike).
# "este" and "pues" are fillers too, but also real words, so they stay: dropping them could hide
# a real word.
FILLERS = frozenset({"eh", "ehm", "em", "emm", "mm", "mmm", "hm", "hmm", "ah", "uh", "um", "eeh"})


def spoken_words(text: str) -> list[str]:
    """The words of a transcript, folded, with hesitation sounds removed."""
    return [w for w in speech_fold(text).split() if w not in FILLERS]
