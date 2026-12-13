"""Tests for the voice spike's pure scoring. The vendor calls are never run in the test suite."""

import json

from evals.corrections import load_cases
from evals.scoring import Case, Expected, score_case
from evals.voice_scoring import (
    Clip,
    ClipKind,
    ClipResult,
    Preservation,
    audible,
    clip_to_json,
    edit_distance,
    find_spoken,
    parse_clip,
    preservation,
    score_stt,
    select_clips,
    speech_fold,
    transcript_case,
    word_errors,
)
from evals.voice_spike import MANIFEST, load_clips


def test_speech_fold_ignores_what_speech_cannot_carry() -> None:
    assert speech_fold("¿Cómo ESTÁS?") == "como estas"
    assert speech_fold("¡Qué  bien,   gracias!") == "que bien gracias"
    assert speech_fold("pingüino") == "pinguino"


def test_speech_fold_keeps_n_tilde() -> None:
    # ñ is its own letter: "año" and "ano" are different words.
    assert speech_fold("Año") == "año"
    assert speech_fold("año") != speech_fold("ano")


def test_find_spoken_matches_whole_words_after_folding() -> None:
    transcript = "yo soy, muy cansado"
    span = find_spoken(transcript, "soy muy cansado")
    assert span is not None
    assert transcript[span[0] : span[1]] == "soy, muy cansado"
    assert find_spoken("Está bien", "esta") == (0, 4)
    assert find_spoken("estación", "esta") is None  # not a whole word
    assert find_spoken("soy eh muy cansado", "soy muy cansado") is None


def test_audible_excludes_spelling_and_accent_only_mistakes() -> None:
    assert audible(Expected("soy", "estoy", "ser_estar"))
    assert not audible(Expected("esta", "está", "grammar"))  # only the accent differs
    assert not audible(Expected("aver", "a ver", "spelling"))


def test_edit_distance_and_word_errors() -> None:
    assert edit_distance(["a", "b", "c"], ["a", "x", "c", "d"]) == 2
    assert word_errors("Ayer fui al cine.", "eh ayer fui al cine") == (0, 4)  # filler ignored
    assert word_errors("Ayer fui al cine.", "ayer fue al cine") == (1, 4)


ERROR = Expected("soy muy cansado", "estoy muy cansado", "ser_estar", ("estoy cansado",))


def test_preservation_outcomes() -> None:
    assert preservation("Yo soy muy cansado.", ERROR) is Preservation.PRESERVED
    assert preservation("Yo estoy muy cansado.", ERROR) is Preservation.SMOOTHED
    assert preservation("Yo estoy cansado.", ERROR) is Preservation.SMOOTHED  # alt form
    assert preservation("Hoy hay mucho cansancio.", ERROR) is Preservation.LOST


CASES = {
    "err": Case(id="err", message="Yo soy muy cansado.", expected=(ERROR,)),
    "ok": Case(id="ok", message="Ayer fui al cine.", expected=()),
}
CLIPS = [
    Clip("e-err", ClipKind.ERROR, "Yo soy muy cansado.", case_id="err"),
    Clip("c-ok", ClipKind.CLEAN, "Ayer fui al cine.", case_id="ok"),
    Clip("s-01", ClipKind.SPONTANEOUS, None, prompt="¿Qué tal?"),
]


def test_score_stt_when_the_stt_smooths_the_mistake() -> None:
    metrics = score_stt(
        CLIPS,
        CASES,
        [
            ClipResult("e-err", "Yo estoy muy cansado.", 0.4),
            ClipResult("c-ok", "Ayer fui al cine.", 0.2),
            ClipResult("s-01", "pues bien", 0.3),
        ],
    )
    assert metrics.preserved == 0.0
    assert metrics.smoothed == 1.0
    assert metrics.invented == 0.0
    assert metrics.wer == 1 / 8  # one substitution over 4 + 4 scripted words
    assert metrics.outcomes == {"e-err": "smoothed"}
    assert metrics.latency_p50 == 0.3


def test_score_stt_counts_failures_and_invented_words() -> None:
    metrics = score_stt(
        CLIPS,
        CASES,
        [
            ClipResult("e-err", "", 1.0, error="500"),
            ClipResult("c-ok", "Ayer fue al cine.", 0.2),
        ],
    )
    assert metrics.failed == 1
    assert metrics.clips == 2
    assert metrics.invented == 1.0
    assert metrics.error_items == 0


def test_transcript_case_repoints_mistakes_at_the_transcript() -> None:
    heard = transcript_case(CASES["err"], "yo soy muy cansado")
    assert heard.message == "yo soy muy cansado"
    assert heard.expected[0].original == "soy muy cansado"
    assert heard.expected[0].corrected == ERROR.corrected

    # A smoothed mistake cannot be found, so it scores as a miss even with no predictions.
    smoothed = transcript_case(CASES["err"], "yo estoy muy cansado")
    result = score_case(smoothed, [], 0, 0.0)
    assert result.matched == 0
    assert result.n_expected == 1
    assert not result.passed


def test_clip_json_round_trip() -> None:
    for clip in CLIPS:
        assert parse_clip(json.loads(clip_to_json(clip))) == clip


def test_committed_manifest_matches_the_correction_cases() -> None:
    """Fails when corrections.jsonl changes in a way that changes the selection: rebuild with
    `python -m evals.voice_spike manifest`, and re-record any clip whose script changed."""
    cases = load_cases("all")
    assert load_clips() == select_clips(cases), f"rebuild {MANIFEST.name}"
    by_id = {c.id: c for c in cases}
    for clip in load_clips():
        if clip.kind is ClipKind.SPONTANEOUS:
            assert clip.script is None
            continue
        assert clip.case_id is not None
        case = by_id[clip.case_id]
        assert clip.script == case.message
        assert all(audible(e) for e in case.expected)
        assert (clip.kind is ClipKind.CLEAN) == (not case.expected)
