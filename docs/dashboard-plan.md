# Dashboard v1 plan

**Status:** implemented (weeks are Monday-start UTC, as proposed).

**Goal:** one mobile-first screen that shows whether you are improving and what to work on, built
only from data Charla already stores. No migration, no LLM calls.

## What it shows

1. **Headline card:** corrections per 100 words this week vs last week, with the change.
2. **Category trends:** a ranked list of error categories. Each row has the category, this week's
   rate, an 8-week sparkline and a direction arrow. Tapping a row expands example sentences.
3. **Recurring mistakes:** the top 5 `original -> corrected` pairs you have made more than once,
   each with one example sentence.
4. **Consistency and history:** conversations per week for the last 8 weeks, plus the 5 most recent
   conversations (scenario, messages sent, corrections, link to the summary if ended).

## Metric definitions

- **Rate** = corrections / words written x 100. Words are whitespace-separated tokens in user
  messages.
- **Only checked messages count.** `messages.corrections IS NULL` means "not checked or check
  failed", so those messages are excluded from both the numerator and the word count. Otherwise a
  failed correction call would look like a clean message and flatter the rate.
- **Weeks** are Monday-start, in UTC (there is no timezone setting yet). The window is the current
  week plus the 7 before it. Weeks with no checked words have a `null` rate, drawn as a gap.
- **Direction** compares the last 2 weeks against the 2 before. Up or down only if the rate moves
  by more than 15%, otherwise flat. `null` when either period has no checked words.
- **Minimum data:** a category with fewer than 5 corrections in the window gets `trend: null`
  and the UI shows "not enough data" instead of a sparkline.
- **Recurring mistakes** group by the lowercased, whitespace-normalised `(original, corrected)`
  pair (reusing `normalize` from `app/corrections.py`). Exact match is crude: near-duplicates such
  as "estoy" / "Estoy" merge but "es aburrido" / "era aburrido" do not. Good enough for v1; semantic
  grouping belongs with learner memory (phase 7).

## API

`GET /api/dashboard` returns:

```
DashboardOut
  generated_at
  window_weeks: 8
  headline: { this_week_rate, last_week_rate, change_pct | null, words_this_week }
  categories: [ { category, total, this_week_rate, weekly_rates: [8 x float|null],
                  direction: "up"|"down"|"flat"|null, examples: [SummaryExample x up to 3] } ]
  recurring: [ { original, corrected, category, count, example_sentence } ]   # max 5, count >= 2
  weeks: [ { week_start, conversations, messages_sent, corrections, words } ]  # 8 entries
  recent: [ { id, scenario, created_at, ended_at, messages_sent, corrections } ]  # 5 entries
```

Categories are ordered by `total` descending. A category with no corrections in the window is
omitted.

## Backend changes (`api/`)

- `app/schemas/dashboard.py`: the models above. Reuse `SummaryExample` and `ErrorCategory`.
- `app/dashboard.py`: pure `build_dashboard(conversations, messages, now) -> DashboardOut`, in the
  style of `app/summary.py`. No I/O, so it is unit-testable without Postgres.
- `app/store.py`: add `list_user_messages_since(since)` to the `Store` protocol and `SqlStore`, and
  `list_conversations_since(since)` (the existing `list_conversations` is capped at 50 and not
  windowed). Update the in-memory fake in `tests/conftest.py`.
- `app/routers/dashboard.py`: `GET /dashboard`, registered in `app/main.py` alongside the others.
  Log with structlog: counts only, never message text.
- Data volume is one learner, so aggregate in Python rather than writing JSONB SQL. Revisit if it
  gets slow.

## Frontend changes (`web/`)

- `api.ts`: `getDashboard()` and its types.
- `Sparkline.tsx`: inline SVG polyline, no chart dependency. Handles `null` gaps by breaking the
  line, a single point as a dot, and an `aria-label` describing the trend for screen readers.
- `Dashboard.tsx`: the four sections as stacked cards at narrow width. Empty state when there are no
  checked messages yet ("Finish a conversation to see your progress").
- Routing: `#dashboard` in `App.tsx`; a link from `Home.tsx`. The hash scheme treats any other
  value as a conversation id, so `dashboard` must be matched first.
- Styles in `index.css`, narrow viewport first.

## Speaking pace

**Status:** implemented. A card under the headline shows how fast you speak in spoken messages,
compared with a target for your level.

### What it shows

- **Words per minute** over the last two weeks, with a verdict in plain words: slow, a little
  slow, just right, a little quick or quick.
- **A scale** with the just-right band and your position on it, and one line of advice.
- **Week by week:** the last four weeks that had enough speech, as numbers.
- **The basis:** the target, the just-right range, and how much speech the number rests on.
- **Before any timed speech:** an invitation to use the mic instead.

### Definitions (`api/app/pace.py`)

- **Pace** = words / speaking time, pooled: total words over total time, so a long turn weighs
  more than a short burst. Pauses inside a turn count, because hesitating is part of how fast you
  get your meaning across (this is "speech rate" in fluency research).
- **Words** are the transcript's words with hesitation sounds (eh, em, mm) left out. "Este" and
  "pues" stay, since they are also real words.
- **Speaking time** is `messages.speech_ms`: from the first to the last moment of voice in the
  recording, measured in the browser. It is not the recording's length, which includes the
  silence while the button is held before and after speaking. For a 12-word, 5-second turn, one
  second of that dead air turns 144 wpm into 120, enough to call everyone slow.
- **Which messages count:** spoken, with a measured `speech_ms` of at least 1 s, and at least 3
  words. Voice messages recorded before `speech_ms` existed are left out.
- **Minimum:** under 30 s of speech in a period gives no rate, and no verdict.
- **Weeks** are the dashboard's: Monday-start, UTC. The verdict uses the last two weeks pooled,
  so it still means something on a Monday morning.

### Measuring speaking time (`web/src/speechSpan.ts`)

While recording, the browser reads the microphone's level every 50 ms, each read covering about
43 ms of audio. A read at or above an RMS level of 0.02 counts as voice. A run must last at least
two reads (100 ms), so a single tap or click is ignored. The span runs from the start of the first
such run to the end of the last. Spans under 0.5 s are reported as unknown.

The 0.02 threshold was checked only against Chromium's fake microphone, whose beeps peak around
0.3 with noise suppression on. **Check it on a real phone in a real room:** if quiet speakers come
out as unknown, lower it; if background noise counts as speech, raise it.

### Targets and verdicts

| Level | Target (wpm) | Just right (wpm) |
| --- | --- | --- |
| A2 | 90 | 77 to 103 |
| B1 | 110 | 94 to 126 |
| B2 | 130 | 111 to 149 |

Verdicts are bands around the target: under 0.70 of it is slow, 0.70 to 0.85 a little slow, 0.85
to 1.15 just right, 1.15 to 1.35 a little quick, and above that quick. The target follows the
learner's current level setting, not the level of each conversation: it answers "how am I doing
now?".

**These targets are judgment, not a standard.** No published words-per-minute norm for Spanish
learners by CEFR level was found. The anchors are:

- A study of English learners describing pictures measured 118 wpm at B2, 142 at C1 and 174 for
  native speakers ([paper](https://www.birmingham.ac.uk/documents/college-artslaw/corpus/conference-archives/2017/general/paper229.pdf)).
- Speech rate rises with proficiency ([Taiwan Journal of TESOL](https://ah.lib.nccu.edu.tw/bitstream/140.119/132489/1/10.pdf),
  [University of Groningen](https://research.rug.nl/en/publications/fluency-measures-and-l2-speaking-proficiency-levels/)).
- Words-per-minute figures compare poorly across languages, and Spanish is fast in syllables but
  carries less per syllable ([speech tempo](https://www.wikipedia.org/wiki/Speech_tempo),
  [Donders Institute](https://blog.donders.ru.nl/a-fast-spanish-speaker-thats-not-saying-much/?lang=en)).

The targets sit one step above each level (the B1+1 principle) and slightly under the English
figures. They live in `TARGET_WPM` and `BANDS` in `app/pace.py`, so tuning them is a two-line
change. Once there is real data, the learner's own trend is a better guide than any fixed number.

## Tests

- `api/tests/test_dashboard.py`: rate maths, unchecked messages excluded, week bucketing at a
  Monday boundary, min-data rule, direction thresholds, recurring grouping, empty database.
- Router test with the fake store.
- `web/src/Dashboard.test.tsx` and `Sparkline.test.tsx`: renders sections, empty state, gap handling,
  expand a category row.
- Before finishing: `uv run pytest`, `uv run ruff check .`, `uv run mypy app`, and in `web/`
  `npm test`, `npm run lint`, `npm run build`.
- Look at it in a real browser at ~390px width with seeded data (a small dev-only seed script in
  `api/scripts/`, not part of the app).

## Order of work

1. Schemas and `build_dashboard` with tests (the logic is the risky part).
2. Store methods, router, router test.
3. `api.ts`, `Sparkline`, `Dashboard`, route and link, with tests.
4. Seed script, then check it visually at phone width.

## Out of scope for v1

Time-spent metrics (conversation duration includes idle time, so it misleads), vocabulary tracking,
"mistakes you've stopped making", flashcards and naturalness (see the roadmap), and any timezone
or dialect setting.

## Open questions

- Is Monday-start UTC weeks acceptable until a timezone setting exists?
- Should the 15% flat threshold and the 5-correction minimum be tuned once there is real data?
- Are the speaking-pace targets right for this learner? Revisit after a few weeks of real speech.
