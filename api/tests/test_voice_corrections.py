"""Voice mode for corrections: the prompt section and the transcription-noise filter."""

from app.corrections import check_message, drop_transcription_noise
from app.prompts import build_correction_system_prompt
from app.schemas.conversation import InputMode
from app.schemas.correction import Correction, CorrectionReport, ErrorCategory
from app.schemas.settings import Level
from app.speech_text import fold_with_map, speech_fold
from tests.conftest import FakeLLM


def _c(original: str, corrected: str, category: ErrorCategory) -> Correction:
    return Correction(original=original, corrected=corrected, category=category, explanation="e")


REAL = _c("soy muy cansado", "estoy muy cansado", ErrorCategory.SER_ESTAR)
ACCENT_ONLY = _c("esta", "está", ErrorCategory.GRAMMAR)
CASE_AND_PUNCTUATION = _c("hola como", "Hola, ¿cómo", ErrorCategory.GRAMMAR)
SPELLING = _c("hechar", "echar", ErrorCategory.SPELLING)


def test_voice_prompt_adds_transcript_rules_and_text_prompt_does_not() -> None:
    text = build_correction_system_prompt(Level.B1)
    voice = build_correction_system_prompt(Level.B1, InputMode.VOICE)
    assert "written by" in text and "spoken by" in voice
    assert "transcribed automatically" in voice
    assert "transcribed" not in text
    assert "{" + "voice_rules}" not in text + voice  # no placeholder left behind
    assert "CEFR B1" in voice


def test_filter_drops_only_what_speech_cannot_carry() -> None:
    report = CorrectionReport(corrections=[REAL, ACCENT_ONLY, CASE_AND_PUNCTUATION, SPELLING])
    kept, dropped = drop_transcription_noise(report)
    assert kept.corrections == [REAL]
    assert dropped == 3


def test_filter_keeps_n_tilde_changes() -> None:
    # "ano" -> "año" is a different word, not an accent mark.
    report = CorrectionReport(corrections=[_c("ano", "año", ErrorCategory.VOCABULARY)])
    assert drop_transcription_noise(report)[1] == 0


async def test_check_message_filters_voice_but_not_text() -> None:
    llm = FakeLLM()
    llm.report = CorrectionReport(corrections=[REAL, ACCENT_ONLY])
    message = "yo soy muy cansado y esta bien"

    voice = await check_message(llm, message, None, Level.B1, InputMode.VOICE)
    assert [c.original for c in voice.corrections] == ["soy muy cansado"]
    assert voice.dropped == 1

    text = await check_message(llm, message, None, Level.B1, InputMode.TEXT)
    assert [c.original for c in text.corrections] == ["soy muy cansado", "esta"]
    assert llm.correct_calls[0][3] is InputMode.VOICE
    assert llm.correct_calls[1][3] is InputMode.TEXT


def test_speech_fold_and_offset_map() -> None:
    assert speech_fold("¿Cómo  ESTÁS?") == "como estas"
    folded, index = fold_with_map("¡Sí, año!")
    assert folded == "si año"
    assert [index[0], index[-1]] == [1, 7]
