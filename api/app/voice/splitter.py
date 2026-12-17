"""Cut the agent's streamed reply into sentences for text-to-speech (decision 9).

A sentence is the smallest unit that still sounds natural when synthesised on its own, and
sending each one as soon as it is complete lets the first audio play while the rest of the reply
is still being written.
"""

import re
import unicodedata

# A "." after these is not the end of a sentence. Lower-case, without the dot.
ABBREVIATIONS = frozenset(
    {
        "sr", "sra", "srta", "sres", "dr", "dra", "ud", "uds", "etc", "ej", "p", "pág", "núm",
        "aprox", "av", "avda", "vs", "lic", "ing", "prof", "dto", "tel", "admón",
    }
)  # fmt: skip
_ENDERS = ".?!…"
_CLOSERS = "\"'»”’)]"
_MARKDOWN = re.compile(r"[*_#`~>|]")


def speakable(text: str) -> str:
    """Remove what TTS would read out or stumble on: markdown markers and emoji."""
    text = _MARKDOWN.sub("", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "So")
    return " ".join(text.split())


class SentenceSplitter:
    """Feed it the reply chunk by chunk; it returns each sentence once the sentence is complete.

    A sentence ends at ., ?, !, … or a line break, but only once what follows has arrived: the end
    mark must be followed by whitespace and then a word that does not start lower-case. That keeps
    "3.5", "10.000" and «¡ya voy!» y se fue in one piece, and waits rather than guesses at the
    end of a chunk. A "." after a common abbreviation ("Sr.", "p. ej.", "etc.") does not end a
    sentence either.
    """

    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, chunk: str) -> list[str]:
        self._buffer += chunk
        sentences: list[str] = []
        start = 0
        i = 0
        while i < len(self._buffer):
            char = self._buffer[i]
            if char == "\n":
                sentences.append(self._buffer[start:i])
                start = i + 1
            elif char in _ENDERS:
                end = i + 1
                while end < len(self._buffer) and self._buffer[end] in _ENDERS + _CLOSERS:
                    end += 1
                if end == len(self._buffer):
                    break  # can't tell yet whether the sentence goes on
                if self._buffer[end].isspace() and not self._abbreviation(start, i):
                    following = self._buffer[end:].lstrip()
                    if not following:
                        break  # wait for the next word to see how it starts
                    # A new sentence never starts lower-case: «¡ya voy!» y se fue.
                    if not following[0].islower():
                        sentences.append(self._buffer[start:end])
                        start = end
                i = end
                continue
            i += 1
        self._buffer = self._buffer[start:]
        return [s for s in (speakable(s) for s in sentences) if s]

    def flush(self) -> list[str]:
        """The rest of the reply, once it has finished streaming."""
        rest, self._buffer = speakable(self._buffer), ""
        return [rest] if rest else []

    def _abbreviation(self, start: int, dot: int) -> bool:
        if self._buffer[dot] != ".":
            return False
        words = self._buffer[start:dot].split()
        return bool(words) and words[-1].lower().lstrip("¿¡(\"'«") in ABBREVIATIONS
