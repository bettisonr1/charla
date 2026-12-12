from app.schemas.settings import Level
from evals.reply_scoring import ReplyStats, check_levels, reply_stats, sentences, words


def _zipf(word: str) -> float:
    return 2.0 if word in {"desafortunadamente", "sobremesa"} else 6.0


def test_sentences_and_words_handle_spanish_punctuation() -> None:
    text = "¡Hola! ¿Qué desea tomar? Tenemos pescado."
    assert len(sentences(text)) == 3
    assert words("¿Qué desea?") == ["qué", "desea"]


def test_reply_stats() -> None:
    stats = reply_stats(["Hola, buenas tardes. ¿Qué desea tomar?", "Desafortunadamente no."], _zipf)
    assert stats.n_replies == 2
    assert stats.mean_sentence_words == (3 + 3 + 2) / 3
    assert stats.max_sentence_words == 3
    assert stats.rare_word_rate == 1 / 8


def test_reply_stats_empty() -> None:
    assert reply_stats([], _zipf) == ReplyStats(0.0, 0, 0.0, 0)


def _stats(mean: float, rare: float) -> ReplyStats:
    return ReplyStats(mean, 0, rare, 1)


LIMITS = {Level.A2: 10, Level.B1: 14, Level.B2: 20}


def test_check_levels_passes_when_both_measures_rise() -> None:
    stats = {
        Level.A2: _stats(7, 0.02),
        Level.B1: _stats(10, 0.05),
        Level.B2: _stats(14, 0.09),
    }
    assert check_levels(stats, LIMITS) == []


def test_check_levels_reports_flat_or_inverted_measures_and_limit_breaches() -> None:
    stats = {
        Level.A2: _stats(11, 0.05),
        Level.B1: _stats(10, 0.05),
        Level.B2: _stats(14, 0.09),
    }
    problems = check_levels(stats, LIMITS)
    assert any("sentence length did not rise from A2 to B1" in p for p in problems)
    assert any("rare-word rate did not rise from A2 to B1" in p for p in problems)
    assert any("A2 mean sentence length 11.0 is over the limit" in p for p in problems)
