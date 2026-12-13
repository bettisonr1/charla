# Phase 5 spike: how to run it

Runbook for step 5.0 of [phase-5-plan.md](phase-5-plan.md). The plan explains *why* the spike
measures what it does. This file is the *how*. Everything runs from `api/` on your machine, because
it needs vendor API keys and a microphone.

Budget about two hours: 30 minutes recording, 30 minutes running vendors, 30 minutes rating voices,
and some time to read the results.

## What's in the box

| Piece | What it is |
|---|---|
| `evals/cases/voice_spike.jsonl` | The 45 clips to record: 25 sentences with known mistakes and 15 clean sentences (all taken from the correction eval's dev split), plus 5 open questions to answer freely |
| `evals/cases/tts_sentences.txt` | 15 agent-style replies for the voice comparison, with `¿¡`, numbers, times, "Sr." and an English word |
| `evals/voice_spike.py` | The commands below |
| `evals/voice_vendors.py` | One small adapter per vendor. Throwaway: the winners are rewritten into `app/voice/` in the MVP |
| `evals/voice_scoring.py` | The scoring, unit-tested in CI (`tests/test_voice_scoring.py`) |

Recordings and synthesised audio go to `api/evals/audio/`, which is gitignored. Results go to
`api/evals/results/`, also ignored unless you `git add -f` one on purpose.

### How the manifest was chosen

`python -m evals.voice_spike manifest` builds the manifest from `corrections.jsonl`
deterministically:
- **Error sentences** must be audible. Cases whose expected mistake is spelling, or only an accent
  mark (`esta` → `está`), are left out, because no transcript could show them.
- **Every error category is covered** (round-robin) before any category repeats.
- **The first 15 clean dev cases** are the clean set.
- **A test fails** if `corrections.jsonl` changes in a way that changes this selection. Rebuild the
  manifest and re-record any clip whose script changed.

## 1. Keys

Copy the new lines from `.env.example` into `api/.env`. Fill in keys only for the vendors you want
to test; the others are skipped. As a starting point, test every STT and TTS vendor below whose
free tier or trial you can get.

| Vendor | STT | TTS | Settings |
|---|---|---|---|
| Deepgram | `deepgram` (default model `nova-3`) | | `DEEPGRAM_API_KEY` |
| OpenAI | `openai` (`gpt-4o-transcribe`; also try `gpt-4o-mini-transcribe`) | `openai` (`gpt-4o-mini-tts`) | `OPENAI_API_KEY` |
| ElevenLabs | `elevenlabs` (`scribe_v1`) | `elevenlabs` (`eleven_flash_v2_5`) | `ELEVENLABS_API_KEY` |
| Cartesia | | `cartesia` (`sonic-2`) | `CARTESIA_API_KEY` |
| Azure | | `azure` (regional neural voices) | `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION` |

**Model names change often.** Each command takes `--model`. Check each vendor's docs for its
current best Spanish model before you start. The adapters were written from the vendors' public
REST docs and tested against a mock server only, never a live API. If a vendor rejects a request,
the error body is printed: compare it with their current docs, then fix the adapter (it's one
function).

**Not included:**
- **Speechmatics:** its batch API queues jobs, so its latency wouldn't be comparable. Its
  streaming API would be.
- **Local Whisper:** a heavy dependency.

Add either if the first results are disappointing.

## 2. Record (30 min)

    uv run python -m evals.voice_spike record

Open http://localhost:8765 in Chrome. Each clip shows its sentence:
1. Press **Record**, say it, press **Stop**.
2. Listen back.
3. Press **Keep and next**.

The page records with the same settings the app will use (echo cancellation, noise suppression,
auto gain), so the vendors hear what the app will send them.

**Say the mistakes exactly as written.** This is harder than it sounds: if you know Spanish well
enough, you will fix "yo soy muy cansado" to "estoy" without noticing. Every clip you fix by
accident makes a vendor look worse than it is at keeping mistakes. Listen back to every clip.

Read at your normal speaking pace, not carefully enunciated. For the 5 open questions, answer for
15–30 seconds as you would in a conversation, with hesitations. Those clips are the realism check:
STT smoothing is strongest on hesitant speech, which reading aloud doesn't produce.

**On a phone:** browsers only allow the microphone on `https://` or `localhost`, so this page won't
work from your phone over the local network. If you want to test phone audio too, record a few
clips with your phone's voice recorder and save them as `api/evals/audio/clips/<clip id>.m4a`. The
clip ids are in the manifest and on the page. Any of `.m4a .mp4 .webm .ogg .mp3 .wav` is picked up.
iOS's recorder produces AAC in an MP4 container, the same format iOS Safari will send in the
app.

## 3. Speech to text (5 min per vendor)

    uv run python -m evals.voice_spike stt --vendor deepgram
    uv run python -m evals.voice_spike stt --vendor openai
    uv run python -m evals.voice_spike stt --vendor openai --verbatim
    uv run python -m evals.voice_spike stt --vendor openai --model gpt-4o-mini-transcribe
    uv run python -m evals.voice_spike stt --vendor elevenlabs

`--verbatim` sends a prompt asking for an exact transcript ("No corrijas nada"), for vendors that
accept one. It tests the plan's decision 6: does asking for verbatim keep more of your mistakes?

Each run prints every transcript next to its script, then the scores:

| Line | Meaning | What good looks like |
|---|---|---|
| **error preservation** | Share of your mistakes still in the transcript (compared ignoring case, punctuation and accents) | ≥ 0.90. The number that matters most |
| **smoothed by STT** | Share the STT turned into the *correct* form: the grammar-fixing problem itself | As low as possible. High means corrections will miss real mistakes |
| otherwise lost | Misheard as something else | Low |
| **invented on clean** | Share of correct sentences that came back with a different word | Low. Each one is a potential false correction |
| WER | Word error rate across scripted clips, hesitations ignored | Secondary. A low WER can come *from* smoothing |
| latency p50 / p90 | Seconds per clip after a warm-up call | p50 ≤ ~0.8 s fits the MVP budget |

**Read the spontaneous transcripts yourself.** No score is computed for them, because there is no
script. Look for hesitations kept or dropped, false starts, and any mistake you know you made that
has disappeared.

## 4. Corrections on transcripts (top two STT runs)

The end-to-end check: run the real correction model on what each STT heard, and compare with the
same sentences typed.

    uv run python -m evals.voice_spike corrections --stt deepgram-nova-3
    uv run python -m evals.voice_spike corrections --stt openai-gpt-4o-transcribe-verbatim

`--stt` takes the label printed by the `stt` run. This calls Claude (it needs `ANTHROPIC_API_KEY`),
3 runs by default, with the typed sentences as a baseline in the same run. The MVP bar from the
plan:
- **recall** drops by **≤ 0.10**
- the **false-positive rate** rises by **≤ 0.05**

**Caveat:** this uses today's *text-mode* correction prompt. The voice-mode prompt and filter
(plan, decision 8) are not built yet. They are what stops transcription noise such as missing
accents and fillers from being flagged, so expect false positives to look worse than they will be.
**The comparison between vendors is still fair,** because they all use the same prompt. Re-run this
step once voice mode lands, to check the absolute bar.

## 5. Text to speech (5 min per voice)

    uv run python -m evals.voice_spike tts --vendor azure --dialect spain
    uv run python -m evals.voice_spike tts --vendor openai --dialect spain
    uv run python -m evals.voice_spike tts --vendor elevenlabs --dialect spain --voice <voice id>
    uv run python -m evals.voice_spike tts --vendor cartesia --dialect spain --voice <voice id>

- **Each run** synthesises the 15 replies at 1.0× and 0.85× and saves the MP3s. It reports **time
  to first byte** (TTFB). The MVP budget wants TTFB p50 ≤ ~0.4 s.
- **Azure and OpenAI** have a default voice for each dialect. **ElevenLabs and Cartesia** need a
  voice id: pick a native Spanish voice for the dialect from their voice libraries.
- **Cartesia's adapter has no speed control,** so it only produces 1.0× (check their docs if you
  want 0.85×).
- **Test only the dialects you care about.** If you haven't decided, compare `spain` and `neutral`.

## 6. Rate the voices blind (20 min)

    uv run python -m evals.voice_spike rate

Open http://localhost:8765. For each sentence, the voices appear in a random order labelled A, B,
C…, so you don't know which vendor is which:
- Rate each clip 1–5 for how natural it sounds as a conversation partner.
- At 0.85×, also judge whether slowing it down made it worse.
- Press **Save** when done. You can rate in several sittings; every saved file counts.

## 7. Report and decide

    uv run python -m evals.voice_spike report

This prints markdown tables of the newest result for each vendor, model and voice. Paste them into
a "Spike results" section in `phase-5-plan.md`, then apply the plan's decision rule:

1. **STT:** best end-to-end correction result whose latency fits. Ties go to the one that also
   streams and gives word timestamps (needed in 5.2 and Phase 6).
2. **TTS:** best rating among voices that exist for your dialects, with TTFB p50 under ~0.4 s.
3. **Price** only breaks near-ties.

Also note:
- **How often transcripts invented a word on clean speech.** If it's often, the plan's "that's not
  what I said" button moves into the MVP (decision 5).
- **Anything surprising in the spontaneous clips.**

## Cost

Small. 45 clips is about 3–4 minutes of audio per STT run. The TTS runs total about 1,500
characters per voice at two speeds. The corrections step costs as much as one run of the existing
correction eval on 40 sentences, times 2 (typed and heard), times the number of runs.
