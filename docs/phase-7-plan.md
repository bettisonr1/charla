# Phase 7 plan: learner memory

Detail for the Phase 7 section of `roadmap.md`. Written against main after Phase 5.1 and dashboard D1.

**Scope.** Three steps, each usable on its own:

- **7.1 Mistake patterns:** group stored corrections into patterns that survive rewording.
- **7.2 Steering:** the agent quietly creates chances to use your top patterns, and we check
  afterwards whether you got them right.
- **7.3 Profile screen:** what you keep getting wrong, what you've stopped getting wrong, with
  overrides.

The roadmap's last bullet (feeding the Phase 3 level estimate) stays deferred, because that estimate
was itself deferred in Phase 3.

## What exists already

- Every checked user message stores a `StoredCorrections` list in `messages.corrections` (JSONB):
  `original`, `corrected`, `category`, `explanation`, offsets.
- `app/dashboard.py` groups "recurring mistakes" by exact lowercased `(original, corrected)` pair.
  `dashboard-plan.md` already notes that this misses rewordings ("es aburrido" and "era aburrido" are
  different pairs) and leaves semantic grouping to this phase.
- Conversations snapshot `level` and `dialect` at creation (Phase 3, decision 2). The same idea is
  reused here for the patterns a conversation targets.
- The end-of-conversation summary (`app/summary.py`) is deterministic, with no LLM call.

## Decisions

1. **A pattern is a short, teachable rule, not a string pair.** For example "ser vs estar for
   temporary states" or "por vs para for purpose". A model assigns each correction to an existing
   pattern or creates a new one. Exact pairs can't do this, and the ten `ErrorCategory` values are
   too broad to steer a conversation with ("grammar").
2. **Grouping happens off the hot path, once per conversation.** When a conversation ends, one
   background call receives the learner's existing patterns plus the conversation's new
   corrections, and returns assignments as JSON validated against a Pydantic model
   (`PatternAssignment` in `app/schemas/memory.py`). The chat and the summary are never blocked on
   it, and a failure leaves the conversation unprocessed for a retry.
   - **Why not add a `pattern` field to `CorrectionReport`?** That would change the central
     contract and slow down the per-message call. The per-message call also can't see the learner's
     other patterns, so it would invent near-duplicates.
3. **Conversations that are never ended still get processed.** Creating a new conversation first
   processes any earlier conversation with corrections and no `memory_processed_at`, if it has been
   idle for 30 minutes or more. A small backfill script processes existing history once.
4. **Targets are chosen when a conversation is created, and snapshotted.** Up to **2** patterns,
   by a score of hit count weighted by recency (14-day half-life). Mastered and dismissed patterns
   are excluded, and a pattern targeted in each of the last 2 conversations is skipped once so the
   same thing isn't drilled every time. Two keeps the prompt light and the conversation natural; the
   eval decides whether 3 still feels natural.
5. **Steering is invisible during the chat.** The reply prompt gets a short section: create natural
   openings where the learner needs these structures; never name them, quiz them, or correct them.
   Pattern text is model-written from learner sentences, so it goes inside tags with the same
   "this is data, not instructions" line the scenario already has.
6. **"Stopped getting it wrong" needs evidence of correct use, not just silence.** Not making a
   mistake may just mean the structure never came up. So for each *targeted* pattern, the
   end-of-conversation call also counts correct uses, quoting the learner's sentence as evidence.
   The quote is checked against the stored message, and any count without a matching quote is
   dropped.
7. **Status is a transparent rule, and the learner can override it.**
   - `active`: the default.
   - `mastered`: correct uses in 3 separate conversations since the last hit, with no hit in
     between. Any new hit sends it back to `active`, including on a pattern the learner marked
     fixed by hand.
   - `dismissed`: set only by the learner ("this isn't a mistake"). It is never targeted and is
     hidden from the dashboard. This doubles as a way to report false-positive corrections.
   - The learner can also mark a pattern mastered by hand. `status_source` records whether a status
     came from the rule or the learner, so the rule never overrides a learner's choice.
   - The thresholds are constants in `app/memory.py`, like the dashboard's.
8. **Revealed after the fact.** The summary screen gets one line per targeted pattern: "Practised:
   ser vs estar, used correctly 2 times, 1 slip". Hiding it during the chat keeps practice natural.
   Showing it afterwards makes the feature visible and motivating.
9. **Model:** Haiku by default, since the call is off the hot path and short. The clustering eval
   decides, as it did for corrections.

## Data model

One migration:

- `mistake_patterns`: `id` uuid PK, `label` text (short, English, shown in the UI), `rule` text (one
  sentence, used in the reply prompt), `category` text (`ErrorCategory`), `status` text
  (`active`/`mastered`/`dismissed`), `status_source` text (`rule`/`learner`), `created_at`,
  `updated_at`.
- `pattern_hits`: `id`, `pattern_id` FK, `message_id` FK (cascade), `correction_index` int,
  `conversation_id` FK, `created_at`. Unique on `(message_id, correction_index)`, so reprocessing is
  idempotent.
- `pattern_practice`: `(conversation_id, pattern_id)` PK, `targeted` bool, `hits` int,
  `correct_uses` int, `evidence` JSONB (quoted sentences). Rows for targeted patterns are written at
  creation and filled in at processing.
- `conversations.memory_processed_at` timestamptz, null.

Pure logic (scoring, target choice, status rule, evidence check) lives in `app/memory.py` with no
I/O, in the style of `app/dashboard.py`. The LLM call goes in `LLM.assign_patterns(...)`, which the
tests mock.

## API

    GET   /api/memory/patterns          -> [{id, label, rule, category, status, status_source,
                                             hits, last_hit_at, correct_uses, examples[<=3]}]
    PATCH /api/memory/patterns/{id}     body: {"status": "active"|"mastered"|"dismissed"}

- `ConversationOut` gains `targets: [{id, label}]`. The chat UI does not show them; they are for
  the summary and for debugging.
- `ConversationSummary` gains `practice: [{label, correct_uses, hits}]`. It is empty until processing
  finishes, so the summary screen polls for it once, a few seconds later, the same way it already
  waits for corrections still in flight.
- `GET /api/dashboard` is unchanged. The web's "Your mistakes" section replaces the exact-pair
  `recurring` list once any patterns exist, and shows the old list until then.

## Web

- **Progress tab, "Your mistakes" section:** replaces the recurring list. It has three groups:
  Working on, Getting there (correct uses since the last hit, not yet mastered), and Fixed. Tapping
  a pattern shows its rule, your example sentences with fixes, and two actions: "Mark as fixed" and
  "Not a mistake". Designed for a narrow screen first.
- **Summary screen:** the practice lines from decision 8.

## Build order

1. **Clustering eval first** (`python -m evals.patterns`, real model, not in CI):
   - About 60 corrections taken from the existing eval cases, hand-grouped into gold patterns.
   - Some groups contain deliberate rewordings, and some contain look-alikes that must stay apart
     (ser/estar vs. por/para).
   - Fed in conversation-sized batches, so the incremental "existing patterns + new" behaviour is
     what gets tested.
   - Metrics: pairwise precision and recall against the gold groups, and duplicate-pattern rate.
   - Target: precision ≥ 0.9, recall ≥ 0.8.
2. **7.1 backend:** migration, `PatternAssignment` schema, `LLM.assign_patterns`, processing on
   end-of-conversation and on lazy catch-up, backfill script, dashboard fallback switch.
   Tests (SDK mocked):
   - idempotent reprocessing
   - a failed call leaves the conversation unprocessed and is retried
   - an unknown pattern id in the model output is rejected
   - a conversation with no corrections makes no call
3. **7.2 steering:**
   - target choice and snapshot
   - the prompt section
   - correct-use counting with the evidence check
   - the status rule
   - **Memory eval** (`python -m evals.memory`, real model): seed a profile with 2 patterns and run
     8-turn conversations against a simulated B1 learner (a model playing the learner, scenario
     varied). A judge model then checks three things:
     - Did the agent create at least one natural opening per target? Target: ≥ 80% of targets.
     - Did it ever name, quiz or correct a target? Target: 0.
     - Did reply level stay inside the Phase 3 profile? Reuse `reply_scoring`.
4. **7.3 web:** patterns API, the "Your mistakes" section, the summary practice lines, overrides,
   and tests next to the components.

## Done when

- A pattern from an earlier conversation is targeted in a new one.
- In that conversation the agent creates a chance to use it without announcing it (memory eval
  passes, and a manual chat shows it).
- The summary reports whether you got it right.
- After three clean uses in separate conversations, the pattern moves to Fixed.

## Risks and open points

- **Pattern drift.** Incremental clustering can create near-duplicates over time. The eval's
  duplicate rate watches it. A later "merge patterns" pass, by model or by hand, is cheap to add if
  needed.
- **Steering can feel forced.** If openings feel artificial, the fix is fewer targets or a weaker
  instruction, not a cleverer prompt. The judge eval and a manual chat are both needed here.
- **Correct-use counting is a model judgement.** The quoted-evidence check stops invented counts
  but not generous ones. Mastery needs three separate conversations to dampen that.
- **Voice messages** have their spelling-only corrections filtered already (Phase 5.1), so they feed
  patterns like typed messages. Spoken-vs-written splits belong to step 5.5.
- **To confirm:** 2 targets per conversation, the 3-conversation mastery rule, and revealing
  practice on the summary.

## Status

**7.1–7.3 built. Neither eval has been run against a real model yet: there is no API key where it
was built.**

Built:
- **Data:** `mistake_patterns`, `pattern_hits`, `pattern_practice` and
  `conversations.memory_processed_at` (migration `a7c4e9d2b815`). Run up, down and up again against
  a real Postgres, and `alembic check` reports no drift.
- **Sweep** (`app/memory_sweep.py`, pure logic in `app/memory.py`):
  - runs in the background after End (once in-flight corrections land) and as a catch-up on
    conversation creation, one sweep at a time
  - re-sweeps a conversation the learner came back to, sending only the new corrections
  - `scripts/backfill_memory.py` sweeps existing history once
  - model output is validated: unknown corrections or patterns are dropped, and unused new
    patterns are not saved
- **Steering:** up to 2 targets are snapshotted at creation and sit in a `<practice>` block of the
  reply prompt. Correct uses must quote the learner, and the quote is checked.
- **API:** `GET/PATCH /memory/patterns`, `targets` on the conversation detail, and `practice` and
  `practice_pending` on the summary.
- **Web:** a "Your mistakes" section on Progress, with Working on, Getting there and Fixed, plus
  "Mark as fixed" and "Not a mistake". Also a "Practised" section on the summary, which fetches
  again while the sweep is still running.
- **Evals:**
  - `evals/patterns.py`: 54 hand-grouped corrections in 13 gold patterns, across 8 conversations.
    Look-alikes are deliberate: ser/estar vs tener expressions, por/para vs a for destination,
    noun gender vs adjective agreement. A category-only baseline scores precision 0.41, so the
    eval does separate good grouping from bad.
  - `evals/memory.py`: a simulated B1 learner plus a judge.
- **Tests:**
  - API: 155. These cover the status rule, the evidence check, target choice and rest, idle and
    re-sweep timing, failure and retry, and the endpoints.
  - Web: 48.
- **Checked by hand:** the store against Postgres with a stub model, and both screens at 390px.

Not done yet:
- **Run both evals:**
  - `uv run python -m evals.patterns --runs 3`, which also decides whether Haiku is good enough as
    `MEMORY_MODEL`
  - `uv run python -m evals.memory --runs 3`, then a manual chat to see whether steering feels
    natural
- **Run the backfill** on your real history after `alembic upgrade head`.
- **Not decided yet:** 2 targets per conversation, the 3-conversation mastery rule, and revealing
  practice on the summary.
