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
