# Phase 3 plan: level adaptation

Detail for the Phase 3 section of `roadmap.md`. Written against the Phase 2 code.

**Scope.** Settings, a level-driven reply prompt, and level-aware corrections. The roadmap's third
bullet (a per-skill estimate nudged after each conversation) is deferred: the level is whatever the
learner sets, and nothing adjusts it. The summary screen is unchanged.

## Decisions

1. **One settings row, no user table.** Auth is still "none, single user". A singleton
   `learner_settings` table holds `level` and `dialect`.
2. **Level and dialect are snapshotted onto each conversation** when it is created. Changing the
   setting affects new conversations only, so the register never shifts under the learner mid-chat,
   and old conversations and evals stay reproducible. Phase 7 will also want to know the level a
   mistake was made at.
3. **Levels A2, B1, B2** (default B1). Assumption, to confirm: A1 has too little Spanish to hold a
   role-play, and C1 needs different prompts (idiom, nuance) than "simplify". Both are a new profile
   plus eval cases later; the `Level` enum is the only place that changes.
4. **Dialects: `neutral`, `spain`, `mexico`, `argentina`** (default `neutral`). Assumption, to
   confirm. Dialect only changes the reply prompt (vocabulary, `tú`/`vos`/`vosotros`). Corrections
   keep accepting any valid regional variant (already a rule in the correction prompt), so the
   correction prompt takes the level but not the dialect.
5. **Level is described by constraints, not a label.** "Write at B1" does not move the model off its
   default register; concrete limits do. Each level has a profile (sentence length, allowed
   grammar, vocabulary guidance, how many new words) and the prompt is built from it.
6. **Target is one step above the learner (level+1),** as a stretch: at most one or two new words or
   structures per reply, guessable from context. Reply length rules from Phase 1 stay level-independent.
7. **Corrections get the level, as a ceiling on what counts as an error.** An error is something a
   learner at this level should be expected to get right. "A more advanced way to say it" is never a
   correction; at most it goes in `natural_rewrite`. Conversely at B2, stilted register that a B1
   would be forgiven for is worth flagging.

## Data model

New migration:

- Table `learner_settings`: `id` (smallint PK, always 1, `CHECK (id = 1)`), `level` text, `dialect`
  text, both `NOT NULL` with the defaults above. Seeded with one row in the migration so reads never
  need an upsert.
- `conversations` gains `level` and `dialect` (text, `NOT NULL`, server default `'B1'` / `'neutral'`
  so existing rows backfill as what they effectively were).

Enums live in `app/schemas/settings.py` as `StrEnum`s (`Level`, `Dialect`) and are the single source
of truth; the DB stores their string values and Pydantic validates both directions.

## API

    GET /api/settings    -> {"level": "B1", "dialect": "neutral"}
    PUT /api/settings    body: same shape, both fields required; 422 on unknown values

`POST /api/conversations` copies the current settings onto the new conversation. It takes no new
body fields: the setting is the one source of truth, which keeps "switching the level setting" a
single action. `ConversationOut` gains `level` and `dialect` so the chat header can show them.

`Store` gains `get_settings()` and `save_settings()`; `create_conversation` reads the settings in
the same transaction. The fake store in tests gets the same methods.

## Prompts

`app/prompts.py` becomes level-aware, with the profiles in one table next to the templates:

    LEVEL_PROFILES: dict[Level, LevelProfile]
    LevelProfile: learner (str), target (str), sentence_words (int), grammar (str), vocabulary (str)

Illustrative contents (final wording is tuned in the eval, step 1):

| Learner | Target | Sentence length | Grammar to use | Avoid |
|---|---|---|---|---|
| A2 | A2+ | up to ~10 words | present, pretérito indefinido, `ir a` + infinitive | subjunctive, compound tenses, idioms |
| B1 | B1+ | up to ~14 words | + imperfecto, perfecto, simple future, basic `quiero que` | long subordinate chains, rare idioms |
| B2 | B2+ | up to ~20 words | + full subjunctive, conditionals, passive, connectors | only truly rare or literary words |

- `build_system_prompt(scenario, level, dialect)`: the hardcoded "CEFR level B1 … one step above
  B1" lines become profile text, plus one dialect line (for `neutral`: "avoid strongly regional
  words; where one exists, prefer the widely understood one").
- The "one or two new words per reply, guessable from context" rule is explicit in every profile;
  it is what makes the target a stretch rather than just easier.
- `_reply` reads `conversation.level` and `conversation.dialect`, not the live setting.
- `CORRECTION_SYSTEM_PROMPT` becomes `build_correction_system_prompt(level)`; the prompt text moves
  from a constant to a template, with the "(CEFR B1)" mentions replaced and the ceiling rule from
  decision 7 added. `LLM.correct(message, context, level)` carries the level through;
  `check_message` passes `conversation.level`. The correction `explanation` stays in simple Spanish,
  pitched at the learner's level.

## Web

- A small **settings control on Home**: level selector and dialect selector, loaded from
  `GET /api/settings` and saved on change. Segmented buttons for level (three choices, one-handed
  on a phone), a `<select>` for dialect. Copy says it applies to new conversations.
- **Chat header** shows the conversation's level (for example "B1") so it is clear which level is
  in play. No in-chat switching.
- `api.ts` gets `getSettings` / `saveSettings` and the `Level` / `Dialect` types.

## Build order

1. **Eval first.** Two additions to `api/evals/`:
   - *Level dimension on correction cases.* Optional `"level"` per case in
     `corrections.jsonl` (default `"B1"`, so the 74 existing cases are unchanged). Add ~20 cases:
     sentences that are clean at B1 but have a real issue at B2 (and the reverse: an advanced
     construction the A2 learner is not expected to produce correctly, where flagging the *absence*
     would be wrong), including C1-style stylistic choices that must not be flagged at B1. Report
     recall and false-positive rate per level.
   - *Reply-level eval* (`python -m evals.replies`): a canned role-play run at A2, B1 and B2 against
     the real model, a few runs each. Measures mean sentence length and a rare-word rate (share of
     words outside the top-N of a Spanish frequency list, via `wordfreq`, as a dev-only dependency).
     Done-when check: both measures rise monotonically A2 < B1 < B2, and A2 replies stay under the
     profile's sentence limit. Not in CI, like the correction eval.
2. **Backend.** Enums and `learner_settings` model + migration, `conversations.level/dialect`
   columns, store methods, settings router, level-aware `build_system_prompt` and correction prompt,
   `LLM.correct(level)` plumbing. Tests (SDK mocked): settings round-trip and validation;
   conversation snapshots settings and a later settings change does not alter it; the system prompt
   contains the profile for each level and the dialect line; the correction call receives the
   conversation's level; existing correction and conversation tests still pass.
3. **Tune.** Run the reply eval and the level-split correction eval against Haiku and Sonnet; adjust
   profile wording until the monotonic check holds and the per-level correction targets from
   `phase-2-evals.md` are met. Re-confirm the correction model choice here, since the prompt changed.
4. **Web.** Settings control, header level, API client, tests (`Home.test.tsx`, header in
   `Chat.test.tsx`).

## Done when

Switching the level setting and starting a new conversation visibly changes the vocabulary and
sentence length of the agent's replies (the reply eval shows it numerically, and a manual A2-vs-B2
chat shows it by eye), and a stylistic choice that is fine at B1 is not flagged at B1.

## Risks and open points

- **Profiles are prompt engineering,** so expect a few tuning rounds in step 3. The eval exists to
  make that measurable rather than a feel.
- **Rare-word rate is a proxy.** Frequency lists favour Spain/neutral text, so dialect-specific
  words can look "rare". Fine for a relative A2 < B1 < B2 check; do not read it as an absolute level.
- **Level-aware corrections can drift permissive.** The per-level false-positive and recall numbers
  guard both directions; the rule "when in doubt, report nothing" stays.
- **Deferred:** the per-skill estimate and level suggestion on the summary. When it is built, it
  reads `conversations.level` so it knows what level each conversation was at.

## Status

Built: `Level`/`Dialect` enums, `learner_settings` table and `conversations.level/dialect` columns
(migration `5d2b8e41c7a9`), `GET/PUT /settings`, settings snapshotted at conversation creation, level
profiles and dialect rules in the reply prompt, level ceiling in the correction prompt
(`build_correction_system_prompt(level)`, `LLM.correct(..., level)`), 20 level-tagged correction
cases (94 total) with a per-level table in the eval output, the reply-level eval
(`evals/replies.py`, pure scoring in `evals/reply_scoring.py`), and on the web a settings control on
Home plus a level badge in the chat header and conversation list.

Not done yet (needs `ANTHROPIC_API_KEY`; nothing here was run against a real model):
- **Step 3, tuning.** Run `uv run python -m evals.replies --runs 3` and the level-split correction
  eval for Haiku and Sonnet, then adjust the profile wording until A2 < B1 < B2 holds and the
  correction targets are met. The profile numbers in `LEVEL_PROFILES` are first guesses.
- **Correction model choice** should be re-confirmed, since the prompt changed.
- **The migration** was checked as generated SQL only (`alembic upgrade --sql`), not against a live
  Postgres. Run `uv run alembic upgrade head` once with `docker compose up -d db`.
- The new level cases are synthetic and the `level_diff` pairs are borderline by design; review the
  labels before trusting the per-level numbers.
- **Not seen in a browser:** the web tests pass, but I did not look at the settings control on a phone.

Deviations from the plan:
- `PUT /settings` requires both fields (the plan said so), so `LearnerSettings` has no field defaults;
  defaults live in `app/schemas/settings.py` as `DEFAULT_LEVEL` / `DEFAULT_DIALECT`.
- The conversation list also shows each conversation's level, which the plan did not mention.
