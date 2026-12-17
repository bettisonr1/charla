# Phase 5 plan: voice in and out

Detail for the Phase 5 section of `roadmap.md`. Written against the Phase 3 code (WebSocket chat in
`api/app/routers/conversations.py`, `web/src/useChat.ts`).

**Scope.** A vendor spike (5.0), an MVP (5.1) that makes a keyboard-free conversation possible, and
four follow-up steps (5.2–5.5) that make it fast, useful for listening practice, hands-free, and
measurable. Each step ends with something usable. Pronunciation scoring stays out of scope.

Every decision below gives its reasons and the main alternative it beat, so it can be revisited
when the facts change, not just re-argued.

## The core problem

For most voice apps the hard part is latency. For a language-learning app it is something else:
**speech-to-text (STT) is built to produce fluent text, and in doing so it quietly fixes the
learner's grammar.** Modern STT models decode audio with a language model that prefers likely word
sequences. "Yo sabo" is unlikely and "yo sé" is likely, so a learner's real mistake can be
transcribed away before the correction pipeline ever sees it. The opposite also happens: STT has to
*choose* a spelling for sounds that are identical in speech (*a / ha*, *hecho / echo*, *a ver /
haber*, *esta / está*), and a wrong choice looks to the correction model like a learner error.

So the quality of spoken corrections depends on two things nobody advertises:

1. **Error preservation:** does the transcript keep the learner's mistakes?
2. **Noise immunity:** does the correction step ignore what only STT could have got wrong
   (spelling, accents, punctuation)?

These shape the spike (choose the STT that preserves errors best) and the correction changes
(teach the correction step what a transcript is). Latency matters too, but it is an engineering
problem with known solutions. Error preservation is a product problem, and it gets measured first.

## How a spoken turn works (MVP)

    hold mic ──► record ──► release
                              │  POST /api/voice/transcribe  (audio clip)
                              ▼
                         STT vendor ──► transcript text
                              │  (back to the browser)
                              ▼
          WS {"type":"message", content, input_mode:"voice", audio_ms}
                              │
             ┌────────────────┴─────────────────┐
             ▼                                  ▼
     correction call (as today,          reply stream (as today)
     told it's a transcript)                    │
             │                         sentence splitter
             ▼                                  │ one sentence at a time
     {"type":"corrections"}             TTS vendor ──► {"type":"audio", seq, data}
                                                │
                                         browser plays sentences back to back

Everything to the right of the WebSocket message is the existing Phase 2/3 pipeline. Voice adds a
front end (audio → text) and a back end (text → audio) and leaves the middle alone.

### Latency budget (MVP, estimates to be replaced by measurements)

| Stage | Estimate | Notes |
|---|---|---|
| Upload clip (3–8 s of speech, ~30–80 KB) | 50–150 ms | Small, compressed clip |
| Batch STT | 300–800 ms | Grows with clip length; disappears in 5.2 |
| Browser → WS → saved | ~20–50 ms | Existing path |
| Claude time to first token | 400–900 ms | Model-dependent |
| Tokens until the first sentence ends | 150–400 ms | Shorter openers help |
| TTS time to first byte | 150–400 ms | Vendor-dependent; a warm connection matters |
| Decode and start playback | ~50 ms | |
| **Total, release → first audio** | **~1.1–2.7 s** | |

The roadmap's target is 1.5 s. The MVP targets **2.5 s at p50** because batch STT alone can take up
most of the 1.5 s. Step 5.2 removes the batch STT wait and goes after the 1.5 s. Missing 1.5 s at
MVP is expected. The deliberate choice is to measure the latency honestly from day one rather than
tune it by feel.

## Decisions

### 1. Chain separate services (STT → Claude → TTS), not a speech-to-speech model

**Decision.** Keep Claude as the conversation partner and add speech on both sides of it.

**Why.**
- The product is built on `CorrectionReport`: structured, level-aware, eval-tested corrections of
  the learner's *words*. Speech-to-speech realtime models (audio in, audio out, one model) would
  replace Claude and skip the text step that the correction pipeline, eval set, dashboard and future
  learner memory all read.
- Phase 3's level profiles and dialect rules are prompt work tuned against Claude. A different model
  means doing all of that again.
- The chain is modular: STT, LLM and TTS can each be measured and swapped on their own. That suits a
  project whose central habit is "the eval decides".

**Cost.** The chain adds latency at each hand-off, and turn-taking is harder (step 5.4).
Speech-to-speech models handle interruption and natural turn-taking out of the box. That is a real
loss, but it hurts least with push-to-talk, which is where the MVP starts.

### 2. Speech vendors run on the server, behind small interfaces; not the browser's built-in speech

**Decision.** STT and TTS are called from the API through two protocols in `api/app/voice/`
(`Transcriber`, `Synthesizer`). The browser's Web Speech API is not used.

**Why not Web Speech (browser speech recognition and `speechSynthesis`)?** It is free and needs no
server work, but:
- **Recognition quality and behaviour vary by browser,** and we cannot tune them. Chrome sends audio
  to Google with no control over the model. iOS Safari's support has historically been
  unreliable. We could not run the error-preservation test against a fixed model, because there
  isn't one.
- **We could not measure it in the eval harness,** which only runs server-side Python. The roadmap's
  "seamless" bar says latency and quality are measured, not felt.
- **`speechSynthesis` voices depend on the device,** so the dialect setting cannot pick a voice
  reliably, and quality ranges from good to robotic.

**Why interfaces?** Speech vendors change quickly: new models, prices and Spanish voices appear
every few months. With a small protocol, swapping vendors means changing one file plus a config
value, and tests use fakes the same way they mock the Anthropic SDK. Phase 6 reuses the
`Transcriber` (batch transcription of uploaded media).

### 3. Transcription is its own endpoint, separate from the chat WebSocket

**Decision.** In the MVP the browser POSTs the recorded clip to `POST /api/voice/transcribe`, gets
the text back, and sends it over the existing chat WebSocket as an ordinary message tagged
`input_mode: "voice"`. In 5.2, streaming transcription gets its own WebSocket. The chat socket only
ever carries text from the learner.

**Why.**
- **The chat turn logic stays untouched.** The WS loop already handles turn ordering, interrupted
  turns and reconnects. With this split, a voice message is just a text message with a tag, so all
  of that keeps working with no changes.
- **Transcription is a pure function** (audio in, text out) with no conversation state. Over HTTP it
  is easy to retry, easy to test, and reusable as-is for Phase 6 uploads.
- **Failures are simpler.** If the chat socket drops during an upload, the clip is not lost: the
  POST is a separate request, and the transcript can be sent once the socket reconnects.
- **It leaves room for a review step** (see decision 5) without changing the protocol.

**Cost.** One extra round trip (browser → server → browser → server), about 20–50 ms on the same
connection. That is small against the budget above and goes away in 5.2, where interim and final
transcripts flow continuously.

**Rejected:** sending audio as a binary frame on the chat WebSocket. In chat I suggested this first,
but it would mix a large upload into the socket that streams replies. The loop currently reads text
frames only (`receive_text`). And a clip sent at the moment of a reconnect would be lost.

### 4. Push-to-talk first; hands-free later (5.4)

**Decision.** MVP input is hold-to-talk: press and hold the mic, speak, release to send.

**Why.**
- **Releasing the button is a perfect end-of-speech signal.** Hands-free mode has to *guess* when you
  have finished, and for learners that guess is unusually hard: B1 speakers pause mid-sentence for
  several seconds while searching for a word. A standard endpointer (~500 ms of silence) would cut
  them off constantly. Push-to-talk avoids the problem entirely while the rest is being built.
- **No echo problem.** While you hold the button, the agent's voice has already been stopped, so
  the mic never hears the speaker.
- **It meets the roadmap's done-when** ("without touching the keyboard"). Pressing a mic button is
  not the keyboard.

Hands-free is still worth having, but it is the riskiest step (false triggers, cut-offs, echo), so
it comes after the parts that are useful on their own.

### 5. Auto-send the transcript; add an escape hatch once the data says it's needed

**Decision.** On release, the transcript is sent automatically and appears as your message with a
small mic icon. There is no review-and-edit step. A "that's not what I said" action, which removes
corrections from a misheard message, is planned for 5.2, and moves into the MVP if the spike shows
frequent mishearings.

**Why.**
- A review step makes every turn two actions (speak, then confirm) and needs the screen, which
  defeats the point of speaking.
- Editing a transcript with the keyboard would also let you fix your own mistakes before the
  correction step sees them. That is good for the transcript but bad for learning.
- How often mishearings cause wrong corrections is an empirical question. The spike measures it
  (the "invented difference" rate below). Building the escape hatch before seeing that number would
  be guessing.

### 6. Ask STT for verbatim transcripts

**Decision.** Configure STT to keep fillers, false starts and repetitions ("fui, eh, fue al cine")
where the vendor allows it, and don't add punctuation clean-up beyond what it does by default.

**Why.**
- **Information can be removed later but not recovered.** The correction step can be told to ignore
  disfluencies (decision 8). If STT drops them, they are gone.
- **Self-corrections matter for corrections.** "fui, eh, fue" with a self-repair shows the learner
  knows the right form. A cleaned transcript might keep only the wrong half.
- **Step 5.5 needs them.** Filler rate and false-start rate are fluency measures that need no
  pronunciation scoring.
- Verbatim settings also tend to reduce the language-model smoothing described in "The core
  problem", because the vendor is asked to write down what was said, not what was meant. The spike
  checks whether this holds.

### 7. Fix the transcription language to Spanish

**Decision.** Always send `es` as the language. Never auto-detect.

**Why.** Learners code-switch ("¿cómo se dice *mortgage*?"), and a short clip with one or two
English words can make auto-detection choose English and transcribe the whole clip wrong. A fixed
language still copes with the occasional English word. The dialect setting is not passed to STT:
learners don't speak their target dialect natively, and vendors' Spanish models are generally
trained across regions.

### 8. Mark voice messages, and make corrections transcript-aware

**Decision.**
- New column `messages.input_mode` (`text` | `voice`, default `text`) and nullable
  `messages.audio_ms` (clip length).
- `LLM.correct(..., input_mode)` passes it to `build_correction_system_prompt(level, input_mode)`.
  For voice, the prompt adds a transcript section: the text is an automatic transcript of speech;
  ignore punctuation, capital letters, accent marks and spellings of words that sound the same;
  ignore fillers, repetitions and corrected false starts; judge only grammar and word choice.
- A **deterministic filter** in `app/corrections.py` runs after the model for voice messages. It
  drops any correction with category `spelling`, and any correction whose `original` and `corrected`
  are equal after folding (remove accents, `casefold`, remove punctuation).

**Why a column, and why now?**
- The correction step needs to know whether it is reading typed or spoken text.
- The dashboard (5.5) and learner memory (Phase 7) will want to compare spoken and written errors,
  and a real column is easy to group by.
- `audio_ms` cannot be backfilled, because the audio is not stored (decision 12). Recording it now
  lets 5.5 compute speaking pace for every voice message ever sent.

**Why a filter on top of the prompt?** Prompts are probabilistic: the model will sometimes flag
`esta → está` despite the instruction. That class of false positive can be detected by machine with
certainty, so a few lines of code remove it completely instead of hoping the prompt reaches zero.
The prompt still matters for what a filter can't detect, such as homophones across word boundaries
(*a ver / haber*) and disfluencies. Accent and stress differences that are audible (*hablo /
habló*) also get dropped. That is consistent with pronunciation being out of scope: STT decided
that accent, not the learner's grammar.

**`CorrectionReport` does not change.** `input_mode` is an input to the correction call, not part of
its output, so the contract that the UI, evals and memory depend on stays the same.

### 9. Split TTS by sentence on the server and send it over the chat WebSocket

**Decision.**
- In `_reply`, tokens also go into a `SentenceSplitter`. Each complete sentence is queued for TTS.
- One speech task per reply synthesises sentences **one at a time, in order.** Each result goes to
  the client as `{"type": "audio", "seq": n, "mime": "audio/mpeg", "data": "<base64>"}`. A final
  `{"type": "audio_done"}` follows.
- The splitter cuts after `.`, `?`, `!` or `…` followed by a space or the end of the text. It does
  not cut after common abbreviations (`Sr.`, `Sra.`, `Dr.`, `p. ej.`, `etc.`), or inside numbers
  (`3.5`, `3,5`, `10.000`). Sentences that open with `¿` or `¡` stay whole. Markdown markers and
  emoji are removed before TTS.

**Why sentence by sentence?**
- Audio for the first sentence can start while Claude is still writing the second. This is the
  biggest single latency win available without streaming TTS.
- A sentence is the smallest unit that still sounds natural. Clause- or word-level chunks give TTS
  too little context, and the intonation breaks at every seam.

**Why one at a time instead of in parallel?** Playing a sentence takes 2–4 s and synthesising it
takes ~0.2–0.5 s, so synthesis keeps up easily. Doing them in order keeps them in order for free,
and keeps vendor usage at one request at a time.

**Why base64 inside JSON instead of binary frames?** Every server event stays one JSON object, so
the client has a single parser and the test fakes stay simple. The 33% size overhead is ~5–10 KB per
sentence, which doesn't matter at this scale. Switching to binary frames is an optimisation to make
only if measurement shows it matters.

**Why on the server and not the browser?** The server already holds the token stream. Doing it in
the browser would mean a second network trip per sentence, and the vendor key would have to reach
the browser.

**Failures never break the chat** (the same rule as for corrections). If TTS fails, the server logs
it, sends `{"type": "audio_unavailable"}` once for that reply and stops speaking it. The text reply
continues as normal.

### 10. Speaking is a per-device toggle, not a learner setting

**Decision.** A speaker toggle in the chat header, saved in `localStorage`. The client sends it as
`?speech=1` on the WebSocket URL when connecting, and as `{"type": "speech", "enabled": bool}` when
it changes mid-conversation. The server runs TTS only while it is on.

**Why.**
- Whether you want sound depends on *where you are* (on a train, late at night) and *which device*
  you're on, not on who you are as a learner. Phase 3's `learner_settings` is about the learner.
- The server skips TTS when it's off, so you don't pay for audio nobody hears.
- The URL parameter matters because the server sends the conversation's opening line immediately
  on connect, before any frame from the client could arrive. The frame handles later changes.

### 11. Interrupting: the server stops the old reply's audio, the client drops what's left

**Decision.**
- **Client:** pressing the mic stops playback and empties the audio queue. Audio frames are then
  ignored until the next `user_message_saved`.
- **Server:** when a new learner message arrives, the speech task from the previous reply is
  cancelled before `user_message_saved` is sent.

**Why this works without reply ids.** Frames on one socket arrive in order. Because the server
cancels the old speech task *before* acknowledging the new message, every old audio frame is ahead
of `user_message_saved`, and every frame after it belongs to the new reply. "Ignore audio until the
next ack" is therefore exact.

**Limits.** This handles pressing the mic while the agent is speaking, which push-to-talk needs.
True barge-in (talking over the agent hands-free and having it stop mid-reply) needs more. The WS
loop currently `await`s `_reply` before reading the next frame, so it cannot notice a new message
while a reply is still streaming. That restructure belongs to 5.4, not the MVP.

### 12. Don't store audio

**Decision.** Learner clips are transcribed and then discarded. TTS audio is not stored. In 5.3,
replay re-synthesises with a small cache.

**Why.**
- Voice recordings are personal data, more sensitive than text, and this repo may become public as
  a portfolio. The safest data is data you don't keep.
- Nothing in phases 5–7 needs the audio. The transcript, `audio_ms` and `input_mode` cover the
  dashboard and memory use cases.
- Storage limits and retention are still an open roadmap question (Phases 4 and 6). This avoids
  answering them early.

If pronunciation scoring is ever added, that would be the time to change this, deliberately.

### 13. The TTS voice follows the conversation's dialect

**Decision.** Each `Synthesizer` maps `Dialect` to a voice id (`VOICES: dict[Dialect, str]`). The
voice is chosen from `conversation.dialect`, not the current setting.

**Why.** It is the same reasoning as Phase 3's snapshot: the voice should not change mid-conversation.
And a learner practising Rioplatense *voseo* should hear it with an Argentine accent. `neutral` maps
to a clear, broadly understood voice (in practice usually a Mexican or "Latin American" one).
Whether each vendor has a convincing voice for each dialect is part of the spike.

### 14. Measure latency per stage, end to end, and in the eval harness

**Decision.**
- **Server stage logs (structlog):**
  - `voice_transcribed`: `audio_ms`, `stt_ms`, `text_length`
  - `reply_first_token`: ms since the message arrived
  - `speech_sentence`: `chars`, `tts_ms`
  - `speech_first_audio`: ms since the message arrived
- **Client:** the time from mic release to the first sound actually playing. It is sent back as
  `{"type": "timing", "release_to_audio_ms": n}` and logged by the server.
- **`evals/voice_latency.py`:** replays the spike's recorded clips through transcribe → reply → TTS
  against the real vendors and reports p50 and p90 per stage. Not in CI, like the other evals.

**Why all three?** The server logs show *where* time goes. Only the client sees the whole wait,
including upload and audio start-up, and that is what the ear experiences. The eval script makes the
number reproducible, so a change to the latency can be compared before and after, as the roadmap's
"seamless" bar asks. The logs record lengths and timings, never transcript text (CLAUDE.md
logging rule).

## Step 5.0: vendor spike

**Goal.** Pick one STT and one TTS vendor on evidence, and build a recorded audio set that stays
useful as a permanent eval. How to run it: [phase-5-spike.md](phase-5-spike.md).

### Recording set

- **~40 scripted clips.** 25 sentences with known errors from the correction eval's dev split,
  covering every error category, plus 15 clean sentences. Read them at a normal pace, not carefully
  enunciated, on your phone in a normal room. The case `id`s link each clip to its expected
  corrections.
- **~5 unscripted answers** to scenario prompts ("¿Qué hiciste el fin de semana?"). Reading aloud
  produces cleaner speech than talking, and STT smoothing is strongest on hesitant speech, so these
  are the realism check. They are scored by hand.
- **Storage:** clips go under `api/evals/audio/`, which is **gitignored**. Only a manifest
  (`audio_cases.jsonl`: clip file, case id, script) is committed. The reason is decision 12: it is
  your voice, in a repo that may become public.

### STT measurements

| Measure | How | Why it matters |
|---|---|---|
| **Error preservation** | Share of error cases where the transcript still contains the case's `original` fragment, after folding accents, case and punctuation | Decides whether spoken corrections can work at all. Target ≥ 90% |
| **Invented differences** | Share of clean sentences whose folded transcript differs from the script by a real word | Mishearings become false corrections. Decides whether decision 5's escape hatch moves into the MVP |
| **End-to-end corrections** (top 2 vendors only) | Run the correction eval with each transcript in place of the typed message (voice-mode prompt and filter on), and compare recall and false positives with the text baseline | The number that matters. The two above are cheap filters for choosing which vendors get this test |
| Word error rate (clean set) | Standard | Secondary. A vendor can have a low WER *because* it smooths errors |
| Latency p50/p90 | 3–8 s clips, from where you are | Budget table above |
| Formats | Accepts `audio/mp4` (AAC, iOS) and `audio/webm` (Opus, Chrome) without converting | Avoids running ffmpeg in the request path |
| Also offers | Streaming with interim results and endpointing (5.2, 5.4); batch with word timestamps (Phase 6); a verbatim or "no clean-up" option; a prompt or context parameter | Avoids changing vendor later |
| Price | Per minute | |

LLM-based transcription models that take a prompt get two runs: with no prompt, and with a
"transcribe verbatim, keep grammatical errors and hesitations" prompt. This tests the theory in
decision 6.

### TTS measurements

| Measure | How |
|---|---|
| Naturalness | 15 real Charla replies rated 1–5 by you, blind (vendors shuffled), at normal speed and at 0.85× |
| Dialect voices | Is there a convincing voice for each of `neutral`, `spain`, `mexico`, `argentina`? |
| Time to first byte p50/p90 | From where you are, with a warm connection |
| Spanish text handling | `¿¡`, numbers, times, "Sr.", the occasional English word |
| Speed control | Native speed setting (needed for 5.3; see the pitch note there) |
| Streaming input and output | Can it take text as it streams, and return audio as it is made? (5.2) |
| Price | Per million characters. TTS will be most of the bill, since the agent talks more than the learner |

### Candidates

From the market as of writing. **Check current offerings at spike time**, since this list will go
out of date:
- **STT:** Deepgram, OpenAI's transcription models, ElevenLabs Scribe, Speechmatics, plus local
  Whisper as a zero-cost baseline.
- **TTS:** ElevenLabs, Cartesia, OpenAI TTS, Azure Neural voices (many regional Spanish voices).

Using one vendor for both STT and TTS is a convenience (one key, one bill), not a requirement.

### Decision rule

1. **STT:** the vendor with the best end-to-end correction result whose p50 fits the budget. Ties go
   to the one that also offers streaming and timestamps.
2. **TTS:** the best naturalness among those with a voice for each dialect and a TTFB p50 under
   ~400 ms.
3. Price only breaks near-ties, because at one learner's usage every candidate is cheap.

Results and the choice go into a "Spike results" section in this file.

**Done when** both vendors are chosen with the numbers written down, and `audio_cases.jsonl`
exists.

## Spike results (first pass: OpenAI only)

Recorded by the learner: 45 clips from `cases/voice_spike.jsonl`, holding **30 mistakes** across
25 error sentences, plus 15 clean sentences. With samples this small, a difference of about 0.03
is one clip: read anything closer than that as a tie.

| STT model | Mistakes kept | Smoothed (fixed by STT) | Invented on clean | WER | p50 | p90 |
|---|---|---|---|---|---|---|
| gpt-4o-mini-transcribe + verbatim prompt | 27/30 (0.90) | 1 | 0/15 | 0.022 | 0.40 s | 0.59 s |
| gpt-4o-transcribe + verbatim prompt | 27/30 (0.90) | 1 | 1/15 | 0.022 | 0.86 s | 1.57 s |
| gpt-4o-mini-transcribe | 26/30 (0.87) | 2 | 0/15 | 0.028 | 0.42 s | 0.58 s |
| gpt-4o-transcribe | 21/30 (0.70) | 3 | 0/15 | 0.092 | 0.73 s | 1.23 s |

Corrections on transcripts (gpt-4o-transcribe + verbatim, Haiku, **text-mode prompt**, before
voice mode existed): recall 0.79 typed vs 0.71 heard; false positives 0.01 typed vs 0.10 heard.

TTS: gpt-4o-mini-tts, voice `coral`, Spain accent by instruction: time to first byte p50 0.53 s,
p90 0.79 s. Not yet rated against other voices.

What this showed:
1. **Smoothing is real.** Without the prompt, the flagship STT kept only 21 of 30 mistakes and
   fixed 3 of them into correct Spanish.
2. **The verbatim prompt works** (decision 6): 21 → 27 kept on the same model, WER 9% → 2%. The mini
   model was already literal, so the prompt gained it one clip (a tie).
3. **The corrector handles transcripts.** The recall drop (0.08) is about what losing 3 of 30
   mistakes in transcription predicts (0.79 × 0.10). When a mistake survives transcription, Claude
   catches it as well as when typed.
4. **False positives were the open problem:** +0.09 against a bar of +0.05, measured before the
   voice-mode prompt and filter (decision 8) existed. They are built now. Re-run the corrections
   step to see whether they close the gap.

**Decision (first pass):**
- **STT:** `gpt-4o-mini-transcribe` with the verbatim prompt. It tied for most mistakes kept,
  invented nothing on clean speech, and ran at twice the speed of the flagship model.
- **TTS:** `gpt-4o-mini-tts`, the only voice tested.
- **Why ship it now:** a second vendor comes later, behind the same interfaces (decision 2).
- **Before committing to it for 5.2 and Phase 6,** check whether OpenAI supports the verbatim
  prompt in *streaming* transcription and word timestamps for this model.

## Step 5.1: MVP

### Data model

New migration:
- `messages.input_mode`: text, `NOT NULL`, server default `'text'`, so existing rows backfill
  correctly.
- `messages.audio_ms`: integer, nullable.

`InputMode` is a `StrEnum` in `app/schemas/conversation.py`. `MessageOut` gains `input_mode` so the
UI can show the mic icon after a reload.

### Config (`app/config.py`)

- `stt_provider`, `tts_provider`: names, with `"fake"` available for local dev without keys.
- One API key field per chosen vendor (for example `deepgram_api_key`).
- `max_clip_seconds = 60`, `max_clip_bytes = 2_000_000`.

`.env.example` documents them.

### Voice module (`api/app/voice/`)

    class Transcript(BaseModel):
        text: str
        duration_ms: int

    class Transcriber(Protocol):
        async def transcribe(self, audio: bytes, mime_type: str) -> Transcript: ...

    class Synthesizer(Protocol):
        def synthesize(self, text: str, dialect: Dialect) -> AsyncIterator[bytes]: ...

Also in the module:
- `splitter.py`: `SentenceSplitter`, a pure function with no I/O. It gets the heaviest unit tests,
  since it is all edge cases.
- One file per chosen vendor.
- Fakes for tests.

Vendor clients keep **one long-lived HTTP client** (a shared `httpx.AsyncClient`). A cold TLS
handshake costs 100–200 ms per request, which is cheap to avoid.

### API

    POST /api/voice/transcribe   multipart: audio (file)
      200 {"text": "...", "duration_ms": 4200}
      413 clip too long or too large
      422 nothing recognised ("No te he oído bien" in the UI)
      502 vendor failed (the UI suggests trying again or typing)

Chat WebSocket additions (the docstring in `routers/conversations.py` is updated to match):

    client -> server  {"type": "message", "content": "...", "input_mode": "voice", "audio_ms": 4200}
                      {"type": "speech", "enabled": true}
                      {"type": "timing", "release_to_audio_ms": 1830}
    server -> client  {"type": "audio", "seq": 0, "mime": "audio/mpeg", "data": "<base64>"}
                      {"type": "audio_done"}
                      {"type": "audio_unavailable"}
    connect URL       .../ws?speech=1

- `ClientMessage` becomes a discriminated union on `type`.
- `input_mode` defaults to `text`, so the current client keeps working unchanged.

### Corrections

- Prompt and filter as in decision 8.
- **Eval:** ~15 new `input_mode: "voice"` cases in `corrections.jsonl`. They are lower-case, mostly
  unpunctuated, and without accents, like real transcripts:
  - real errors that must still be flagged
  - transcript-only noise that must not be flagged (`esta` for `está`, `a ver` vs `haber`, no
    `¿`)
  - fillers, and self-corrected false starts that must not be flagged ("fui, eh, fue")
- The eval reports voice cases as their own group, the same way Phase 3 split cases by level.
- Spike transcripts become extra voice cases once the vendor is chosen.

### Web

- **Mic and send share one button,** as in messaging apps. With an empty input it is a mic; once
  you type, it becomes send. It is familiar, fits one-handed use, and adds no extra control to a
  narrow screen.
- **`useRecorder` hook:**
  - Uses `getUserMedia` with echo cancellation, noise suppression and auto gain on.
  - `MediaRecorder` picks the first format `isTypeSupported` accepts: `audio/webm;codecs=opus`,
    then `audio/mp4`.
  - Holds shorter than 300 ms count as an accidental tap and show a "hold to talk" hint.
  - Stops automatically at 60 s.
- **`useSpeechPlayer` hook:** one Web Audio `AudioContext`. Each clip is decoded and scheduled to
  start exactly when the previous one ends. Why Web Audio rather than an `<audio>` element per
  sentence:
  - It gives **gapless** playback.
  - iOS only allows sound after a user gesture. An `AudioContext` unlocked once (on the first mic
    press or speaker toggle) stays unlocked. Separate `<audio>` elements started from WebSocket
    events, with no gesture, can be blocked.
- **States:**
  - **Recording:** a pulsing mic and a timer.
  - **Transcribing:** a placeholder bubble with a spinner, so you never see a blank wait.
  - **Sent:** the transcript bubble with a mic icon. Corrections arrive later, as now.
- **Speaker toggle** in the chat header (decision 10).
- **Mic permission denied:** a one-line explanation. Typing still works.
- **Touch handling:** pointer events. `-webkit-touch-callout: none` and `user-select: none` on the
  button, so a long press on iOS doesn't open a menu or select text.
- **Phone testing over HTTPS:** browsers only allow the mic on secure origins. `localhost` counts,
  but `http://192.168.x.x` does not. Add `npm run dev:https` (Vite basic-SSL plugin,
  `server.host: true`) so the app can be tested on a phone on the same network.

### Build order

1. **Spike (5.0).** It needs real keys and runs on your machine.
2. **Eval first:** voice correction cases, then the prompt and filter, tuned against the eval. This
   needs only the Anthropic key, not the vendors. It goes early because it is the riskiest part and
   doesn't depend on vendor code. This matches Phases 2 and 3.
3. **Backend:**
   - migration and schemas
   - the voice module with fakes, and the splitter
   - the transcribe endpoint
   - WS changes: `speech`, `audio`, cancellation, timing
   - Tests, with vendors faked:
     - splitter edge cases
     - transcribe limits and errors
     - a voice message is saved with its `input_mode`, and the correction call gets it
     - the filter drops spelling-only and accent-only corrections in voice mode only
     - audio frames come in `seq` order, after the reply text starts
     - a TTS failure sends `audio_unavailable` and the text reply still completes
     - a new message cancels the previous reply's audio before `user_message_saved`
     - no audio is sent when speech is off
4. **Web:**
   - hooks, the button and the toggle
   - tests with `MediaRecorder` and `AudioContext` mocked in jsdom
5. **On a real phone** (over HTTPS), then run `evals/voice_latency.py`.

### Done when

- A 10-turn conversation runs on a phone using only the mic button, with replies spoken.
- On the spike set, spoken-correction recall is within 10 points of the text baseline, and the
  false-positive rate is no more than 5 points above it.
- Release → first audio is ≤ 2.5 s at p50 (and ≤ 3.5 s at p90) in `voice_latency.py`.
- Turning TTS off, or a TTS failure, leaves the text chat fully working.

## Step 5.2: Feel (reach 1.5 s)

**Goal.** The roadmap's latency target, and a live transcript while you speak.

- **Streaming STT:** a second WebSocket, `/api/voice/stream`. The browser sends audio as you speak.
  The server relays it to the vendor's streaming API and returns interim and final transcripts,
  which the UI shows live. On release, the final transcript arrives ~200–300 ms later rather than
  after a full batch pass, which removes the biggest stage in the budget.
- **Capture changes to an `AudioWorklet` producing 16 kHz PCM.** iOS `MediaRecorder` chunks (MP4)
  can't be decoded on their own, so they can't be streamed. Raw PCM works everywhere and every
  streaming STT accepts it.
- **The server relays; the browser does not connect to the vendor directly.** The key stays on the
  server, and logging and limits stay in one place. Vendors' short-lived browser tokens would save
  one hop (~20–50 ms). Revisit only if measurement shows the hop matters.
- **Other latency levers,** roughly in order of expected gain, each kept only if `voice_latency.py`
  shows it helps:
  1. **Earlier first chunk:** send the first clause to TTS at a comma once it is ≥ ~25 characters.
  2. **Streaming TTS:** play audio bytes as they arrive, instead of waiting for each sentence's
     whole clip.
  3. **Prompt caching** for the system prompt. It only applies if the prompt passes the model's
     minimum cacheable length, so check that first.
  4. **A faster reply model in voice mode,** only if Phase 3's reply-level eval still passes with
     it.
- **"That's not what I said"** on voice messages: marks the transcript as disputed and hides its
  corrections. Built here unless the spike already moved it into the MVP (decision 5).
- **Slide away to cancel** a recording.

**Done when** release → first audio is ≤ 1.5 s at p50 in `voice_latency.py`, and the transcript
appears while you speak.

## Step 5.3: Listening tools

**Goal.** Make the agent's voice something to practise with, not just output. This comes before
hands-free on purpose: it is low risk, it is probably the most useful voice feature for a B1
learner, and it builds only on MVP parts.

- **Replay** on any agent message: `GET /api/messages/{id}/speech` re-synthesises it, with a small
  disk or memory cache keyed by (text hash, voice). This follows decision 12's "regenerate, don't
  store".
- **Slow (0.85×).** Note: Web Audio's `playbackRate` lowers the pitch along with the speed, which
  sounds unnatural. Use the vendor's speed setting (better quality, one extra request), or an
  `<audio>` element with `preservesPitch`. Decide using the spike's 0.85× ratings.
- **Listening mode:** a header toggle that hides the agent's text until you tap it. This trains
  understanding by ear. Corrections on your own messages are unaffected.

**Done when** you can hide the text, hear a reply, replay it slowly, then reveal it.

## Step 5.4: Hands-free

**Goal.** A full conversation without touching the screen.

- **End-of-turn detection,** tuned for learners:
  - **Silence threshold:** default ~1.2 s, adjustable from 0.8 to 3 s (a device preference, like
    the speaker toggle).
  - **Fillers ("eh", "em", "este")** in the interim transcript reset the timer, because a learner
    who is saying "eh" is still talking.
  - **The vendor's own end-of-turn detection** may be used where it beats a silence timer.
  - **The trade-off:** the roadmap's 1.5 s is measured from *end of speech*. The silence wait comes
    on top of it and is a comfort setting, not latency to optimise away. A learner is better served
    by waiting an extra second than by being cut off.
- **Half-duplex first:** the mic is muted while the agent speaks. Browser echo cancellation is
  unreliable through a phone's loudspeaker, and muting is guaranteed.
- **Then barge-in:** talking over the agent stops it. This needs:
  - **The WS loop restructured** into a frame-reader task plus a turn task, so a new message can
    cancel a reply that is still streaming (see decision 11).
  - **Echo cancellation good enough** that the agent doesn't interrupt itself.
  - **A rule for saving a cut-off reply.** The likely choice is to store only the part that was
    heard, so the history matches what the learner experienced.

**Done when** you can do a 10-turn conversation without touching the phone, with fewer than 1 in 20
turns cut off early (counted by you).

## Step 5.5: Speaking insights

**Goal.** Use the data voice collects to show progress in speaking specifically.

- **Dashboard split by `input_mode`:** errors per 100 words, spoken vs. written. The gap between
  them is the interesting number for most learners.
- **Fluency measures with no pronunciation scoring:**
  - **Speaking pace:** built early, as a card on the progress screen. It uses the measured span
    of voice (`speech_ms`) rather than `audio_ms`, because the recording's length includes the
    silence while the button is held. Definitions and targets: `docs/dashboard-plan.md`,
    "Speaking pace".
  - **Filler rate and false-start rate:** from the verbatim transcripts (decision 6).
  - All are shown as weekly averages, like D3's naturalness rating, because single-message values
    are noisy.
- **"Say it again" drill:** after a flagged voice message, tap "practise" and say the corrected
  sentence. It is checked by comparing the folded transcript with `corrected`. This is production
  practice built from your own mistakes. It is a spoken relative of D2's flashcards and reuses
  their grouping.

**Done when** the dashboard shows spoken-vs-written error rates and a weekly pace trend, and a
flagged spoken mistake can be practised by saying it again.

## Out of scope

- Pronunciation scoring.
- Storing learner audio.
- Speech-to-speech models (decision 1).
- Voice cloning or custom voices.
- Spoken commands ("terminar").

Each would be its own decision later.

## Risks and open points

- **No vendor may preserve errors well enough.** Fallbacks, in order:
  1. an LLM-based transcriber with a verbatim prompt
  2. showing spoken corrections as lower-confidence (dotted underline)
  3. limiting voice-mode corrections to the categories that survive transcription (verb tense,
     agreement and ser/estar usually do)

  The spike tells us which applies.
- **iOS Safari is the most likely source of bugs:** audio unlock, recording formats, the mic in an
  installed web app. Test on a real iPhone early in step 4 of the build, not at the end.
- **The 2.5 s MVP target may be tight with Sonnet's time to first token.** If so, the faster-model
  option moves forward from 5.2, still gated on the reply eval.
- **Sentence-level TTS loses some intonation across sentences.** Some vendors accept the previous
  text as context to smooth this. Note it in the spike.
- **Cost:** low at one learner's usage, but work out a real figure from the spike's prices (agent
  characters per day × TTS rate dominates) before choosing.

## Open questions

1. **Dialect:** if one is settled, the spike only has to test voices for it, which halves the TTS
   comparison.
2. **Monthly vendor budget:** sets how much price matters in the decision rule.
3. **Review before sending:** auto-send is the default here (decision 5). Change it only if you'd
   rather confirm each message, knowing that slows every spoken turn.

## Status

**5.0 run (OpenAI only). 5.1 built on OpenAI; not yet used with real keys or on a real phone.**

Built in 5.1:
- **Voice-mode corrections** (decision 8):
  - a transcript section in the correction prompt; the text-mode prompt is byte-for-byte unchanged
  - a filter in `app/corrections.py` that drops spelling- and accent-only corrections
  - 16 `input_mode: "voice"` eval cases, with the eval reporting voice cases as their own group
  - the spike's `corrections` step now uses voice mode for transcripts, as the app does
- **Data:** `messages.input_mode` and `messages.audio_ms` (migration `8e3f6a2c91b4`). Run up, down
  and up again against a real Postgres, along with the earlier migrations.
- **`app/voice/`:**
  - `Transcriber` and `Synthesizer` interfaces, with OpenAI and fake implementations (`STT_PROVIDER`
    and `TTS_PROVIDER`, `"openai"` or `"fake"`)
  - the sentence splitter
  - the per-reply `Speaker`
  - one long-lived HTTP client
- **`POST /voice/transcribe`.** On the chat socket: `input_mode` and `audio_ms` on messages,
  `?speech=1` and the `speech` frame, ordered `audio` frames, stopping a reply's audio before the
  next message is acknowledged (decision 11), the `timing` frame, and stage latency logs.
- **Web:**
  - a hold-to-talk mic that replaces Send while the box is empty
  - a recording indicator and a transcribing placeholder
  - a "spoken" tag on voice messages
  - a per-device speaker toggle
  - gapless Web Audio playback, unlocked by the first tap
  - dropping the interrupted reply's audio
  - the release-to-first-sound timing report
  - `npm run dev:https` for testing on a phone
- **Tests:**
  - API: 128 (splitter edge cases, transcribe errors, the speech protocol including interruption
    ordering, OpenAI request shapes against a mock transport)
  - web: 44, including the mic, playback, muting, timing and toggle

Verified end to end with fakes: real API, real Postgres, real Vite app and headless Chromium with a
fake microphone. A real WebM recording was uploaded, saved as a voice message with its length; a
planted spelling-only correction was dropped while a real one was flagged; three reply sentences
played back to back; and the browser's timing report reached the server log.

Not verified:
- **No real OpenAI call from the app.** There are no keys or network access where it was built.
  The request shapes match the spike adapters that worked on your machine, and are tested against
  a mock.
- **No real phone yet.** iOS Safari (AAC recording, audio unlock) is the most likely source of
  bugs. Use `npm run dev:https`.
- **No real-model eval run:**
  - the voice eval cases have not been run against a real model
  - the spike's `corrections` step has not been re-run with voice mode
  - so whether the false-positive gap closes is not yet known
- **Latency against the 2.5 s target is unmeasured.** The `evals/voice_latency.py` replay script
  (decision 14) is not built. The server logs (`voice_transcribed`, `reply_first_token`,
  `speech_first_audio`) and the client's `voice_timing` give the numbers per real turn meanwhile.

Deviations from this plan:
- **`Synthesizer.synthesize` returns a whole sentence's audio,** not a stream of bytes. Streaming
  within a sentence is a 5.2 latency lever.
- **No "that's not what I said" button yet.** The spike's clean-speech invented-word rate was 0
  for the chosen model, which is the case where the plan leaves it to 5.2.
- **Splitter rule added during testing:** an end mark followed by a lower-case word doesn't end
  the sentence («¡ya voy!» y se fue).

Next:
1. **Try it with real keys:**
   - `uv run alembic upgrade head`
   - set `OPENAI_API_KEY`
   - `npm run dev:https`
   - talk to it on your phone
2. **Re-run the correction evals with voice mode:**
   - `python -m evals.voice_spike corrections --stt openai-gpt-4o-mini-transcribe-verbatim`
   - `python -m evals.corrections --split dev` (voice cases are reported as their own group)
3. **Another TTS voice and the blind rating,** then a second STT vendor, as planned.
