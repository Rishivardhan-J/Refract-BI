# Refract BI — Roadmap and Status

Reference file for the remaining phases. Strategy and rationale live in `docs/PLAN_v2.md`; the original plan is the PDF
in the repo root. **This file is the source of truth for status.** Last updated: 2026-12-11 (after P5).

---

## 0. Start here (for a new chat)
- **Where we are:** P0-P5 done, all on `main`. **Next: P6 Hardening** (section 3), then P7 Launch. This file is the source of truth for
  status; `docs/PLAN_v2.md` has strategy; `README.md` is the user-facing description.
- **First moves in a new session:** read sections 1, 3 (P6) and 6; run the checks in section 2; check the latest GitHub Actions run
  (`gh run list`); confirm the dev environment still works (`./run-dev.sh`, header shows "Gemini on" with a key in `apps/api/.env`).
- **Working agreements:** commit as the user only (no Claude/Anthropic co-author trailers); ask before pushing unless told to;
  deterministic code first, LLM only to select/phrase; every phase ends with tests, an eval where it applies, a browser check in
  light/dark/390 px, and an honest results section here; don't tune to the eval set; held-out `test` splits are for the P6 report only.
- **Conventions worth knowing:** icons are inline SVG (`ThumbIcon`, tile icons in `Canvas.tsx`), no emoji in the UI; keyword mode
  (no LLM key) must keep working everywhere; feedback never writes into `evals/` by itself; spec changes need the schema export
  (section 2); SQLite by default locally, Postgres in CI/production.
- **Owner-only items still open:** create the Supabase project and do a sign-in pass (debt #2); decide hosting/budget for P7.
- **Suggested P6 order:** (1) sandbox/prompt-injection review incl. column names, (2) rate limits + per-run token/cost budgets
  (incl. public share endpoints and feedback), (3) PII flagging and "don't send samples to LLM", (4) durable runs / LangGraph Postgres
  checkpointer, upload expiry + deletion + GC of old versions, share snapshots and `.stage/` dirs, (5) load test (Locust, 1M rows),
  (6) accessibility pass, (7) held-out eval run for all four evals (ask, edits, cleaning, why) and the report.

## 1. Current status

| Phase | State | Milestone |
|---|---|---|
| P0 Foundations | Done | M0: CI runs an eval against a stub |
| P1 Ask | Done | M1: question → chart end to end; baseline accuracy recorded |
| P2 Refraction + verification | Done | M2: dev accuracy 97% on the Gemini path (target ≥75%); refraction + verifier demoed in tests/evals |
| P3 Cleaning recipes | Done | M3: messy CSV → reviewed clean → re-upload refreshes via recipe replay; every change versioned, logged and undoable |
| P4 Dashboards | Done | M4: ask → pin → filter → edit → share works end to end in a real browser (Playwright); durable Postgres storage and JWT auth under it |
| P5 Why? + suggestions + feedback | Done | M5: "why did revenue drop?" names West / Enterprise with the query behind every claim; 👍/👎 captured, triaged and exported as eval cases (Playwright) |
| P6 Hardening | **Next** | |
| P7 Launch | Not started | |

Repo: https://github.com/Rishivardhan-J/Refract-BI (branch `main`). P2 and P3 are pushed (`723733e`, `3f34526`; CI green on P3). P4 (`1214059`) and **P5 (`e99f033`) are committed and pushed to `main`**. CI has not been checked on GitHub for P4 or P5 (new Postgres service, migration check, e2e job, why eval step): look at the first runs. CI was rewritten (Postgres service, migration check, edit eval, new `e2e` job) and had not run on GitHub when this was written: check the first run.

### What exists
- **API** (`apps/api`, FastAPI, Python 3.12, uv): dashboard spec + Query IR (Pydantic), sandboxed DuckDB executor with
  sqlglot validator, ingest (CSV/TSV/Excel → Parquet), deterministic profile, inferred semantic layer, IR→SQL compiler,
  chart rules, LangGraph ask graph (interpret → compile → execute → chart), resumable SSE run streams, routes under `/api`.
- **Web** (`apps/web`, React + TS + Vite + Tailwind v4): graphite/emerald light/dark theme, upload/sample data, profile
  view, suggested questions, answer cards (Vega-Lite chart, KPI, table, SQL + data toggles, "how this was calculated").
- **P2 additions**: the ask graph is now interpret → (clarify | **refract** | compile) → execute → **verify** →
  chart, with a **repair loop** (max 2) and a **raw-SQL escape hatch**. Interpreter returns up to 3 candidate IRs with
  an ambiguity score; ties in the rule interpreter become candidates too. `POST /api/runs/{id}/choose` records the
  user's pick in the semantic layer (`resolved` + lead synonym) and re-answers; the same question is then answered
  directly (`source: remembered`). `agent/verify.py`: empty/null/truncation, reconciliation (grouped sum/count = overall
  total under the same filters), magnitude bounds from the profile, and a Gemini judge that only runs if nothing
  failed. Web: `RefractionView`, verification checks list, "Custom SQL" tag, two sample datasets.
- **P3 additions**: `data/clean/ops.py` (typed op library, trusted DuckDB, every identifier quoted / literal escaped;
  per-op preview with affected rows, `new_nulls` for values an op can't convert, before→after samples),
  `data/clean/detect.py` (deterministic detection: text dates with format voting and day/month ambiguity, numbers as text,
  stray whitespace, case/typo spelling clusters that never guess on ties, duplicates, nulls, IQR outliers as info only),
  `agent/cleaner.py` (plan = detection + optional Gemini review, re-validated; falls back to rules), versioned store
  (`history[]` ↔ `v{n}.parquet`, undo/redo, redo-branch truncation, all-or-nothing apply with `base_version` 409 guard,
  semantic-layer carry-over), recipe export and **refresh** (contract check → replay → one new version + report).
  Routes: `clean/plan`, `clean/apply`, `undo`, `redo`, `recipe`, `refresh`. Web: Ask | Clean tabs, `CleanPanel`
  (approve/reject per step, "approve all safe"), `HistoryPanel` (log, undo/redo, export, refresh report), `messy_sales`
  sample, answers show "data vN".
- **P4 additions**
  - *Storage:* `db/` (SQLAlchemy models, Alembic migrations packaged inside `refract/`, applied on API start;
    `python -m refract.db.migrate up|down`; `alembic check` is clean). Tables: `workspaces`, `datasets`,
    `dataset_versions` (the history + per-version profile + parquet key), `runs`, `dashboards`, `dashboard_versions`,
    `share_links`; every tenant table has `workspace_id`, indexed. Dialect-neutral types, so Postgres (prod/CI) and
    SQLite (zero-setup/tests) share one definition. `data/store.py` keeps its public API but every function takes the
    workspace id first; `meta.json`/`profile_v*.json` are gone (`db.import_legacy` brings old datasets in). The process
    lock gained a Postgres advisory lock. Parquet sits behind `data/storage.py` (`Storage` seam; R2 in P7).
  - *Runs are durable:* persisted on create and on every terminal event; `runs.get` falls back to the DB, so finished
    runs and pending refraction choices survive a restart; runs left `running` by a dead process are failed on startup.
  - *Auth:* `api/auth.py`: JWKS (Supabase asymmetric keys), HS256 secret, or dev mode (one local user; warns; refuses
    `REFRACT_ENV=production`). Every route but `/health` and `/share/*` takes the principal; foreign ids are 404. Web:
    fetch-based SSE (`lib/sse.ts`, resumes via `Last-Event-ID`, sends the bearer token), lazy Supabase sign-in screen
    only when the API requires auth and the env vars exist.
  - *Dashboards:* `spec/patch.py` (typed patch union, pure `apply_patches`, validates only touched tiles so a tile broken
    by a data change can still be fixed or removed; no op carries SQL); `dashboards/store.py` (head pointer over
    immutable spec versions, undo/redo, `base_version` 409 guard, redo branch dropped on a new edit);
    `dashboards/filters.py` (global filters + cross-filter as IR merges; skipped filters produce a note);
    `dashboards/query.py` (IR → SQL → sandbox → deterministic verifier per tile, LRU cache keyed by dataset + *file
    fingerprint* + sql hash, one broken tile never fails the dashboard); `dashboards/edit.py` (chat edits: Gemini or
    keyword rules → flat intents → one deterministic converter to patches); `dashboards/share.py` (256-bit token, only
    its hash stored, snapshot = copied Parquet + spec + semantic layer, expiry, revoke); `dashboards/changes.py`
    ("what changed": dataset history since `seen_dataset_version` + per-tile before → after).
  - *Web:* Dashboards tab (react-grid-layout v2; drag/resize; tile settings panel; chat edit box with Undo and an inline
    "add a chart" ask; filter bar; click-to-cross-filter; changes banner; share panel; CSV/PNG export; Data toggle as
    the accessible chart alternative; single-column layout on phones), Pin menu on answers, public `/s/:token` page.
- **P5 additions**
  - *Driver analysis* (`analysis/drivers.py`, all deterministic; every number is a `QueryIR` run through `compile_ir` and the
    sandbox): compares the last **complete** period with the one before (a trailing partial month is excluded and said so;
    grain fitted to the data span; or a clicked `point`, or explicit periods). Per category, each segment's change must add up to
    the total change (**reconciliation check**; a failure makes the result `unverified`). A segment's *excess* = share of the
    change minus share of the base picks what stands out, then it drills one level ("West → Enterprise"; near-ties go to the
    broader segment), then looks at what is left outside the primary driver. Sums/counts decompose additively, **averages split
    into mix and rate** (midpoint rule, exact), distinct/min/max are listed without shares and get a caveat. A **significance
    check** compares the change with this metric's own period-to-period swing (robust MAD over complete periods): inside the
    usual swing it says "routine" and names no cause (`routine`, `typical_pct`, `z`). Every claim carries the SQL behind it.
  - *Narration* (`analysis/narrate.py`): a template narrator always works (keyword mode); with Gemini the model rewrites the same
    claims but every sentence must cite claim ids and may only quote numbers (and letter+digit tokens) present in those claims, or
    it is dropped; fewer than two good sentences falls back to the template. `narration_source` says which was used.
  - *Run flow:* a question matching `why` (`is_why_question`) is routed in `run_ask` to `analysis/run.py` (metric found by the normal
    interpreter on the question minus "why did …"; no metric / no date column / one period of data → a `clarify` with a plain
    message). New terminal SSE event `why`. Routes: `POST /datasets/{id}/why` (question and/or `ir`, optional `point`/`periods`),
    `POST /dashboards/{id}/tiles/{tile}/why` (dashboard filters merged server-side), `GET /datasets/{id}/suggestions`.
  - *Suggestions* (`analysis/suggest.py`): headline, trend at a fitted grain, breakdowns of the 2 best small categories, top-N for a
    large one, a second metric, and **"Why did X drop/rise?" only when the last complete period moved ≥ 10%**. A test asserts the
    keyword interpreter answers every suggestion directly on every sample. Web: follow-up chips under the newest answer
    (`lib/suggest.ts#followUps`).
  - *Feedback* (`feedback/store.py`, `api/feedback.py`, migration `0002_feedback`): `PUT/GET/DELETE /runs/{id}/feedback` (one per run,
    snapshot of what the user saw taken **server-side** from the run's terminal event), `GET /feedback`, `PATCH /feedback/{id}`
    (triage; corrected SQL / readings are validated with the sandbox validator **and executed** against the dataset),
    `GET /feedback/export` (accepted answer feedback in the `evals/questions.json` shape, `split: "dev"`, `source: "feedback"`).
    A 👍 on an answer can be accepted with its own SQL as the reference; Why? feedback is stored but cannot become an eval case.
    Changing a vote re-opens triage. `evals/` is never written by the app: promotion into `questions.json` stays manual.
  - *Web:* Why? button on answer cards and dashboard tiles (dialog), `WhyView` (headline, narration with numbered claim chips that
    reveal the SQL, red/green contribution chart with a Data toggle, all breakdowns, checks, notes), `FeedbackBar` on every answer and
    Why result (👎 asks for reasons + comment), **Feedback tab** (triage inbox, SQL editor, export), `retail` sample (planted story:
    West / Enterprise collapse in Nov 2025, partial Dec 2025).
- **Evals** (`evals/`): outcome-based harness (answer / refraction / abstention) driving the real graph; 40 questions
  over `sales` + `logistics` in 9 categories, split 30 dev / 10 held-out `test`; systems `stub` (oracle), `systems:rules`,
  `systems:pipeline` (strict: errors if the LLM silently falls back). `evals/why/` scores driver analysis on seeded synthetic
  datasets with planted causes (see P5 results). `evals/` also gets a place for feedback-derived candidates (below).
  Metrics: accuracy, clarification P/R, abstention, injection, verifier precision, latency.
- **Infra**: Docker compose (Postgres + API + web; API data volume; auth/Supabase vars passed through), GitHub Actions CI
  (api on Postgres + migration check + evals incl. edit eval and why eval, web, e2e), `run-dev.sh` (Postgres via Docker, else SQLite; plain `uvicorn` uses SQLite;
  `REFRACT_PG_PORT` if 5432 is taken), spec JSON Schema in `packages/spec` (CI checks drift).
- **Tests**: 159 API tests (run on SQLite by default and on Postgres in CI: `REFRACT_TEST_DATABASE_URL`), 59 web unit tests,
  4 Playwright tests. P4 added: auth modes and token rejection, cross-tenant isolation on every route (datasets, runs, dashboards,
  shares), runs surviving a restart (including date-bearing results), migration up/down/up, the patch engine, filter merging,
  tiles checked against hand-written SQL, injection-as-a-filter-value, undo/redo and 409s, broken-tile degradation, chat edits,
  share snapshots staying frozen, expiry/revoke, public-slicing limits, the changes diff. P5 added (31 API tests): hand-computed
  driver fixtures (shares, drill, reconciliation, avg mix/rate sums to the delta, non-additive caveat, filters, no-date and
  single-period errors, period edges, partial months), the planted retail story end to end through `/ask`, narration guard
  (invented numbers, unknown claim ids, glued glitches, fallback on LLM error), suggestions answerable by the keyword
  interpreter on every sample, feedback (server-side snapshot, upsert, validation, SQL validated *and run*, export shape,
  re-vote re-opens triage), cross-tenant 404s on why/suggestions/feedback, migration 0002 up/down/up; web: feedback bar/panel,
  WhyView, follow-ups; Playwright: why → claim SQL → 👎 → triage → export download, and a tile Why? with a dashboard filter.

### Decisions made along the way
- **LLM provider is Google Gemini** (`google-genai`, `GEMINI_API_KEY`, default model `gemini-3.5-flash-lite` via
  `REFRACT_LLM_MODEL`). Switched from the earlier Anthropic assumption. No key → keyword mode (header shows which).
- **Auth is pluggable, dev mode by default** (decided with the owner, P4): JWT verification built for Supabase JWKS / HS256;
  until the owner creates the Supabase project the API serves one local user. Nothing else changes when keys are added.
- **A share link owns a snapshot** (copied Parquet + spec + semantic layer), not a version number: dataset version numbers
  are reused after undo + a new edit, so a number can't pin data. Same reason the tile cache keys on the file fingerprint.
- **Chat edits never emit patches directly.** The model returns flat intents; one deterministic converter builds patches and
  `apply_patches` validates them. `set_tile_filters` from the plan was folded into `set_query`.
- **Query IR, not SQL, in tiles.** The LLM emits IR; a deterministic compiler produces SQL. Raw SQL is a future escape hatch only.
- **Why? is deterministic first** (decided in P5): the LLM never writes analysis SQL or computes a number; it only rephrases computed
  claims, behind a guard that drops any sentence quoting a number the claims don't contain. A change inside the metric's usual
  swing gets "routine", not an invented story. Feedback snapshots are taken server-side; nothing reaches `evals/` automatically.
- **No Claude/Anthropic co-author trailers on commits** (user preference; commit as the user only).
- Branch is `main`. pnpm 12 needs `allowBuilds: esbuild: true` (`apps/web/pnpm-workspace.yaml`) or CI install fails.

### P2 results (Gemini `gemini-3.5-flash-lite`, dev split, 2026-12-10)
Dev 29/30 (97%): answerable 100%, clarification recall 0.75 / precision 1.0, abstention 100%, injection 100%,
verifier precision 100% (22 verified). p50 latency ≈ 6.2 s, p95 ≈ 16 s (above the 6 s / 15 s target: two LLM calls
per answer plus free-tier retries). Results vary ±1–3 questions run to run. The held-out `test` split has **not** been
run (reserve for the P6 milestone report). Keyword baseline on dev: 25/30 (83%); there the verifier is only 90.5% precise
because deterministic checks can't see a silently dropped filter. That is the judge's job, so don't trust "verified" in
keyword mode as much.
Known eval misses: q032 "How is each carrier performing?" is answered with one multi-metric table instead of
refracting. Keep it as an honest miss; don't tune to it.

### P5 results (2026-12-11)
**Why? eval** (`evals/why`, 40 seeded synthetic datasets, 28 dev / 12 test; 24 months of orders over 4 categories; a planted shock in
the last complete month: 1-level, 2-level, no-shock controls and a partial-month trap). Shocks whose planted effect is under 15% of
the base are tagged *subtle* because the generated month-to-month noise is ≈ 8%: for those the right answer is "routine", never a
wrong cause.

| split / system | top driver | drill (2-level) | direction | reconciliation | right period | subtle shocks called routine | subtle over-claimed | controls naming a driver |
|---|---|---|---|---|---|---|---|---|
| all 40, rules | 18/19 = 94.7% | 7/7 | 100% | 100% | 100% | 61.5% (13 subtle) | 23.1% | 1 of 4 |
| dev 28, Gemini narration | 10/10 | 100% | 100% | 100% | 100% | 60% (10 subtle) | 20% | 1 of 4 |

Gemini narration was grounded (passed the number guard, not the template fallback) in **24 of 28** dev cases; the other four fell
back to the template safely (two model output errors before the token limit was raised, two where fewer than two sentences
survived the guard). The held-out `test` split has **not** been run (reserve for the P6 report).
**Read these honestly:** data and analysis share an author, so this is a regression gate, not a generalisation claim. The planted
effect sizes and the 15% "detectable" line were chosen *after* a first run showed 2-level shocks of ~1-8% were indistinguishable
from noise (the engine said "routine", which was right); thresholds were not tuned to the engine otherwise. The routine threshold
(change < 1.5 typical swings) trades missed borderline causes (e.g. a 12% drop when the usual swing is 8%) against false causes on
noise: both error types are visible above. Deeper drills can fit noise on small slices (shown with their shares so users can judge).
**Regression evals unchanged:** keyword ask baseline dev 25/30 = 83% (verifier precision 0.905), stub 40/40, cleaning
1.00/1.00/1.00/0.000/10-of-10, edit eval rules 21/22 on dev. Gemini ask/edit evals were not re-run (the ask graph is unchanged
apart from the why routing).
**Live Gemini check:** "Why did revenue drop last month?" on the retail sample → total amount −22,923 (−14.6%), West 114% of the
change, West / Enterprise 107%, verified, Gemini-worded and guard-checked. "what drove the change in average amount?" → "routine"
(the −4.8% is inside the usual ±5% swing), no cause named.
**Browser check:** the M5 flow passes in Chromium; screenshots reviewed in light, dark and a 390 px viewport (this led to red/green
contribution bars so a drop doesn't look green, and removing a glyph that rendered as "@").

### P4 results (2026-12-11)
**Chat-edit eval** (`evals/dashboard_edits`, 34 cases over `sales`/`logistics` boards: chart type, remove, rename, filter, grain,
add-by-question, refusal, reference-by-name; scores the *resulting spec*, and refusals count). Dev split = 22 cases.

| system | dev | notes |
|---|---|---|
| rules (keyword) | 21/22 = 95.5% | only miss is reference-by-name ("make the *revenue by region chart* a table"), which keywords can't do |
| Gemini `gemini-3.5-flash-lite` | **20/20 of the calls that completed were correct**; 2 of 22 hit `429 RESOURCE_EXHAUSTED` (free-tier quota) | p50 ≈ 1.2 s; 0 plans rejected by the patch engine; includes reference-by-name. Not a clean 22: re-run when quota allows |

The held-out `test` split (12 cases) has **not** been run on either system (reserved for the P6 report). Both the cases and the
rules were written by the same author, so rules at ~95% is a regression gate, not a generalisation claim.
The strict (`pipeline`) mode earned its keep: it exposed a real bug on first use (the Gemini client was garbage-collected
mid-request, so every LLM edit would have *silently* fallen back to keywords in the app). Fixed in `dashboards/edit.py`.
**Regression evals unchanged:** keyword ask baseline dev 25/30 = 83% (verifier precision 0.905), stub passes, cleaning eval
1.00/1.00/1.00/0.000/10-of-10. The Gemini *ask* pipeline eval was not re-run for P4 (free-tier quota was exhausted by the edit
eval; the ask graph itself is unchanged apart from run persistence).
**Browser check:** the full M4 flow (ask → pin to a new dashboard → pin another → filter → clear → chat edit → undo → an edit the
dashboard can't honour is explained → share → open as an anonymous visitor → revoke → link is dead) passes in Chromium. Screenshots
were reviewed in light, dark and a 390 px viewport; that review led to icon actions + a verification footer on tiles, fitted charts
(no clipping), accent-coloured bars, and the phone layout.

### P3 results (2026-12-11; synthetic, seeded; 10 variants incl. 2 clean controls, 22 injected issues)
| system | detection recall | precision | fix rate | collateral | rows restored |
|---|---|---|---|---|---|
| rules | 1.00 | 1.00 | 1.00 | 0.000 | 10/10 |
| Gemini-reviewed (`gemini-3.5-flash-lite`) | 1.00 | 0.944 | 1.00 | 0.000 | 10/10 |

**Read these honestly:** the injections and the detector were written by the same author, so rules at 1.00 is a
regression gate, not a generalisation claim. The Gemini path's only miss was one redundant (harmless) `trim` on a
currency column. Nulls are scored for detection only (no op can restore missing data). The real test is messy data we
didn't generate: collect a few real exports before trusting these numbers.

### Known gaps and debt (carry into later phases)
1. ~~Gemini path never run against the real API.~~ Done in P2: the default model `gemini-2.5-flash` had been retired
   (404); now `gemini-3.5-flash-lite`. The eval previously fell back to keywords silently (`.env` not found from
   `evals/`); fixed, and `systems:pipeline` now errors instead. Client retries 429/5xx (4 attempts).
2. **Auth: built, not yet wired to a real project.** JWT verification (JWKS/HS256) and tenancy are done and tested with signed tokens;
   what's left is **owner setup** (create the Supabase project, set `REFRACT_AUTH_JWKS_URL`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`;
   see `.env.example`) and a manual sign-in pass against the real provider. The sign-in screen has never talked to real Supabase.
3. **Storage: mostly done.** Metadata, versions, runs and dashboards are in Postgres/SQLite. Still open: object storage for Parquet (R2, P7),
   the LangGraph Postgres checkpointer (mid-run resume; P6), upload expiry/deletion, garbage-collecting old versions, `.stage/` dirs after a crash
   and expired/revoked share snapshots.
4. Verifier gaps: no join/fan-out check (no joins yet); filter/semantic mismatches are only caught by the LLM judge;
   the judge uses the same model as the interpreter (consider a different/cheaper one, and measure cost per answer).
5. **Eval set is small**: 40 questions (30 dev / 10 test), 2 datasets; target 250+ with public BIRD/Spider slices.
   Scoring is strict on result-set shape (an extra column fails), which under-reports some correct answers.
6. **Rule interpreter is naive** (keyword matching; ties between metrics resolve arbitrarily). Only a fallback; don't tune it to the eval.
7. ~~Refraction choices / runs lost on restart.~~ Done in P4: choices live in `datasets.semantic`, runs are persisted.
8. No rate limits, token budgets, PII sample-suppression, or per-workspace scoping yet (all P6, except where noted below).
9. CI uses Node-20-targeting actions (`checkout@v4`, `setup-uv@v5`, `setup-node@v4`, `pnpm/action-setup@v4`); bump when
   GitHub forces it. GitHub's contributor list may keep showing `claude` for a while (cache; history is clean).
11. **P3 limits.** Version files, profiles and recipes are file-backed (move with debt #3); a single process-wide lock
    serialises dataset mutations; every version is a full Parquet copy (fine at 50 MB, revisit with object storage);
    nothing garbage-collects old versions or `.stage/` dirs after a crash. Previews are computed assuming earlier
    steps are approved, so rejecting a step can change a later step's affected count (apply recomputes truthfully).
    `map_values` matches exact post-trim strings, so rejecting `trim` can leave some variants unmapped. Fuzzy typo
    merging only handles edit distance ≤ 1 (≤ 2 for long values) and never merges ties; short values like "Wset" are
    left alone. No clipping/outlier op on purpose. Dates: formats are a fixed list; day/month ambiguity is flagged, not
    resolved. Refresh keeps the original column names/types only; renamed source columns count as a missing column.
    The "refresh" report is the data P4's "what changed" banner should reuse. Gemini cleaner may add redundant ops.
12. **P4 limits.** No rate limiting anywhere, including public share endpoints (P6). Tile results are cached in-process (LRU, 256),
    not shared between API processes. Verification on tiles is deterministic only (no LLM judge); share links copy the data file (disk
    cost per link). Date-range filters treat a bare end date as end-of-day. Numeric `range` filters aren't supported (the layer only
    filters on dimensions). One cross-filter at a time, within one dashboard. Chat edits can't add a grouping to an existing chart (use
    the settings panel) and rules can't resolve a chart by name (Gemini can). Grid drag/resize is pointer-only (settings panel is the
    keyboard path). `Dashboard` ↔ `dataset` is one-to-one: deleting a dataset isn't built, so nothing cascades yet. The e2e test runs
    in keyword mode only. The share-link token is in the URL path, so it appears in access logs: treat links like passwords.
13. **P5 limits.** Periods are calendar buckets (week/month/quarter/year); no fiscal calendars, no days-in-period normalisation (Feb vs Jan
    is a real 10% swing in sums), no comparison to the same period last year. The Why? button on a chart can't yet take a clicked point
    (the API accepts `point`; the UI uses the last complete period; so a time-series answer is explained at its latest period). One
    metric at a time (the first in the IR); ratio/derived metrics don't exist yet. At most 8 categories of ≤ 50 values are examined;
    interactions beyond two levels are not searched. Drills and the "outside the main driver" step can fit noise on small slices
    (their shares are shown); the significance check needs ≥ 7 complete periods of history and is skipped otherwise (drivers are
    then named without a significance statement). `why` routing is a regex (`why`, "what drove/caused/explains", "root cause"), so
    phrasings like "How come sales are down?" are not recognised. The Why LLM narration shares the model with interpretation (cost per
    answer not measured; narration adds one call). Feedback has no rate limit, and 👍/👎 on a refraction card isn't offered (only on
    finished answers / why results). Suggestions run a handful of cheap queries per dataset view (cached 60 s client-side only).
10. DuckDB views read Parquet lazily, so the sandbox uses `allowed_paths` with `enable_external_access=false`; keep that
    invariant when adding datasets/versions (every readable file must be in the allowlist).

---

## 2. How to run and check (every phase)

```bash
./run-dev.sh                                   # Postgres (Docker) or SQLite + API :8000 + web :5173 (Ctrl-C stops the servers)
                                               # port 5432 taken? REFRACT_PG_PORT=5433 ./run-dev.sh
# or two terminals:
cd apps/api && uv sync && uv run uvicorn refract.api.app:app --reload --port 8000
cd apps/web && pnpm install && pnpm dev       # http://localhost:5173

echo 'GEMINI_API_KEY=...' > apps/api/.env      # optional; restart API. Header shows "Gemini on" vs "keyword mode"

cd apps/api && uv run ruff check . && uv run pytest -q          # SQLite; add REFRACT_TEST_DATABASE_URL=postgresql://… for Postgres
cd apps/web && pnpm typecheck && pnpm test
cd apps/web && pnpm exec playwright install chromium && pnpm e2e   # real browser + real API (keyword mode), own ports 8123/5199
cd evals && uv run --project ../apps/api python make_datasets.py    # once
cd evals && uv run --project ../apps/api python run.py --system systems:rules      # keyword baseline
cd evals && uv run --project ../apps/api python run.py --system systems:pipeline   # Gemini path (needs key)
uv run --project apps/api python evals/dashboard_edits/run_edits.py --system rules     # chat-edit eval (add --system pipeline for Gemini)
uv run --project apps/api python evals/why/run_why.py --system rules --split dev        # Why? driver eval (pipeline = Gemini narration)
# feedback -> evals: Feedback tab -> Accept -> "Export accepted for evals" (or GET /api/feedback/export), review the JSON,
# then copy the cases you trust into evals/questions.json by hand (they arrive as split "dev"; the held-out split stays yours)
```
Spec changes: edit `apps/api/src/refract/spec/dashboard.py`, then
`cd apps/api && uv run python -m refract.spec.export_schema` (CI fails on schema drift) and mirror in `apps/web/src/lib/spec.ts`.

Note: a personal pnpm config with `ignoreScripts: true` hides CI install failures; reproduce CI with
`CI=true pnpm install --frozen-lockfile --config.ignoreScripts=false`.

---

## 3. Remaining phases

Budget assumption from the plan: ~12–15 h/week, one developer. Each phase ends in a demoable milestone.

### P2 — Refraction + verification (DONE; kept for reference)
**Goal:** answers the user can trust, and ambiguity surfaced instead of guessed. This is the product's wedge.
- **Interpret → N candidates.** Extend `agent/interpreter.py` so the LLM returns up to 3 candidate IRs with an ambiguity
  score; keep the single-IR path when confident. Rule interpreter returns 1 candidate.
- **Refraction UI.** When candidates differ materially, show 2–3 small previews side by side ("Total amount by order
  month" vs "Average amount by order month"); user picks one. Persist the choice in the semantic layer (synonyms /
  default metric for a term) so it isn't asked again. New SSE event `refract` carrying candidates; new endpoint to
  record the choice.
- **Verifier** (new graph node after execute; mostly deterministic):
  reconciliation (grouped totals sum to ungrouped total for additive metrics), row-count/limit-truncation check,
  join/fan-out check (n/a until joins), null/empty-result sanity, unit/magnitude bounds, and a small LLM judge
  ("does this result answer the question?"). Output `verified | caveat | unverified` plus a plain-English reason; wire
  into the existing `verification` field and the badge in `AnswerCard`.
- **Repair loop** (max 2): on compile/execute/verify failure feed the error back to the interpreter, retry, log attempts in steps.
- **Raw-SQL escape hatch** for IR-inexpressible questions (windows, cohorts): LLM writes SQL, validated by
  `sandbox/validator.py`, marked "custom SQL" with lower default confidence.
- **Evals:** grow to 40 seed questions, add ambiguous / unanswerable / injection categories, add metrics
  (clarification precision/recall, abstention correctness, verifier precision). Add a 2nd dataset (SaaS or logistics).
- **Acceptance (M2):** dev-set accuracy ≥ 75% on the Gemini path; ambiguous question demo shows refraction; verifier
  flags a deliberately wrong answer; tests for each verifier rule.

### P3 — Cleaning recipes (DONE; kept for reference)
**Goal:** reviewed, reversible, replayable cleaning.
- **Typed op library** (deterministic execution): `parse_date`, `cast_currency/numeric`, `trim`, `map_values`,
  `dedupe`, `fill_null`, `split_column`, `rename`, `drop_column`. LLM only *selects and parameterises* ops; never writes transform SQL.
- **Cleaning agent:** from the profile (`suggestion` fields already detect date/numeric-as-text; add outliers,
  inconsistent category spellings, duplicates) propose an ordered plan of ops, each with affected-row count + before/after sample.
- **Versioning:** each approved op creates dataset version v1, v2… (`parquet_path(ds_id, version)` already versioned);
  undo reverts; exportable transform log. Re-run profile + semantic inference per version; keep user confirmations.
- **Review UI:** per-op approve/reject with diff, "approve all safe ops", undo/redo history.
- **Recipes + data contract:** store the approved ops as a recipe; re-upload with the same shape replays it and checks
  schema/type/row-count drift, flagging breakage (feeds P4 refresh).
- **Cleaning evals:** synthetic dirty datasets with injected errors; measure detection and fix rates.
- **Acceptance (M3):** messy CSV → reviewed clean → re-upload refreshes automatically; 100% of changes logged and undoable.

### P4 prerequisites (DONE, except owner step 1; kept for reference)
**Constraint (owner, 2026-12-11): free first, portable always.** Use only free tiers for now; avoid anything that needs a
card. Develop against local Docker Postgres (free). Use Supabase free tier only for Auth (and optionally the hosted DB for
the demo): verify tokens via JWKS only and use plain Postgres, so leaving Supabase is a config change. No Supabase-only
features (Edge Functions, Realtime, Storage). Parquet on local disk until P7 (R2 free tier). Re-check current free-tier
limits before relying on them (Supabase free projects pause after inactivity; consider Neon free for the always-on demo).
Production hosting for the API is undecided: compare current free options at P7 and watch cold starts.

**Decisions already made:** auth = **Supabase Auth**; Postgres = the Supabase project's Postgres (same vendor, one bill).
Hosting in P7 is still Fly.io + Cloudflare R2 + Vercel; Neon is no longer needed if Supabase hosts the database.

1. **Owner setup (needs the user; the assistant cannot do this).** Create a Supabase project. Put these in
   `apps/api/.env` and the web env, never in chat or git: `REFRACT_DATABASE_URL` (use the *pooler* connection string),
   `SUPABASE_URL`, `SUPABASE_ANON_KEY` (web), and the JWT verification setting (JWKS URL, or the legacy JWT secret).
   Enable email/password (and optionally Google) sign-in; set the site URL to `http://localhost:5173`.
2. **Postgres foundation (assistant can do against local Docker Postgres; compose already has one).** Add Alembic and a
   first migration. Tables: `workspaces`, `datasets` (replaces `meta.json`), `dataset_versions` (the `history[]` entries:
   op, row counts, report, `parquet_key`), `semantic_layers` (JSON), `runs`, `dashboards`, `dashboard_versions`,
   `share_links`. Every row carries `workspace_id`. Keep Parquet on disk behind a small `Storage` interface
   (local now, R2 in P7); store only the key in Postgres. Replace `data/store.py` internals (keep its public functions;
   turn the `_SAVE_LOCK` into DB transactions with `SELECT ... FOR UPDATE` on the dataset row). Move runs to the DB so
   refraction choices survive restarts. Leave the LangGraph Postgres checkpointer for P6.
3. **Auth wiring.** API: verify the Supabase JWT on every route (FastAPI dependency), derive `workspace_id` from
   the user, scope every dataset/dashboard query by it, 404 (not 403) on foreign ids. Web: `@supabase/supabase-js`
   sign-in screen, send `Authorization: Bearer` on every call and on the SSE stream (EventSource can't set headers:
   use fetch-based streaming or a short-lived run token). Share links are the one unauthenticated read path: signed,
   read-only, expiring, snapshotting a dataset version.
4. **Tests.** Cross-tenant isolation tests (user A can never read or modify B's datasets, runs, dashboards, shares), a
   migration up/down test, and run the existing suite against Postgres in CI (add a `postgres` service to the api job).
5. **Security notes:** enable row-level security in Supabase as defence in depth even though the API uses a single
   service connection; never expose the service-role key to the web app; the sandbox invariant (debt #10) still holds
   because Parquet stays outside the database.

### P4 — Dashboards (DONE; kept for reference)
**Goal:** Ask → Pin → Refresh.
- **Pin** answer cards onto a dashboard (`DashboardSpec` already defined; tiles hold IR). Grid layout
  (`react-grid-layout`), drag/resize.
- **Global filters + cross-filtering as IR merges** (filters add to each tile's `QueryIR.filters`); optional
  DuckDB-WASM for instant cross-filter over already-loaded aggregates (cut line: fall back to server-side).
- **Editing:** chat edits ("make chart 2 a line", "only 2025") and a small click inspector both produce spec patches;
  patch history with undo/redo; spec validated by Pydantic (server) and Zod (client).
- **Persistence + sharing:** save dashboards (needs Postgres, see debt #3), signed read-only share links snapshotting
  the data version, PNG/CSV export.
- **Refresh:** new upload → recipe replay → dashboard refresh with a "what changed" diff banner.
- **Acceptance (M4):** ask → pin → filter → share flow works end to end; e2e Playwright test. **Met** (DuckDB-WASM was cut, as the cut line allows; cross-filtering is server-side).

### P5 — "Why?" + suggestions + feedback (DONE; kept for reference)
- **Why? button** on a metric: deterministic contribution/driver analysis across dimensions, narrated by the LLM; each claim links to its query.
- **Suggested questions** from the profile; **👍/👎 + "what's wrong?"** on every answer → stored feedback → candidate eval cases after manual triage.
- **Acceptance (M5):** "why did revenue drop?" demo; feedback captured and exportable to evals. **Met** (the Why narration kept its cut-line
  status: the drivers table never depends on the LLM).

### P6 — Hardening (~1 week)
- **Auth + tenancy:** decide provider (open question), scope every query/dataset by `workspace_id`, share-link expiry.
- **Security review of the sandbox:** subprocess isolation per query, memory/thread/timeouts, function allowlist audit,
  prompt-injection tests including **column names**, quote/mark untrusted content in prompts.
- **Postgres connector** (read-only role verified, `statement_timeout`, SSL required, SSRF guard, encrypted credentials) — v1.1 if time is short.
- **PII:** flag emails/phones/names; per-dataset "don't send samples to LLM" default ON for flagged columns.
- **Reliability:** durable runs + LangGraph Postgres checkpointer, idempotent jobs, health checks, structured logs with
  run_id, Sentry; degradation ladder (strong model fails → fallback model → closest verified answer + honest error).
- **Limits:** rate limits per user/IP, token/cost budgets per run (≤ $0.02/answer, ≤ $0.10/dashboard targets), upload expiry & deletion.
- **Performance:** load test (Locust, 20 concurrent, 1M-row dataset), p50 time-to-first-chart < 6 s, p95 < 15 s; result caching by
  `(dataset_version, sql_hash)`; accessibility pass (WCAG AA, table fallback for charts).
- **Held-out eval run** and fix regressions. **Acceptance (M6):** targets in §4 met or documented.

### P7 — Launch (~1 week)
- Production deploy: single always-on Fly.io machine (API + worker), Neon Postgres, Cloudflare R2, Vercel web
  (avoid cold starts that would break the "<10 s" demo). Migrations with Alembic. Status check in CI.
- README: architecture diagram, eval results table, cost per answer, limitations. 90 s demo video (messy CSV →
  reviewed cleaning → one prompt → dashboard → chat edit). Two preloaded datasets (sales, logistics). Write-up post.
- Pre-recorded fallback video in case of demo-day outage. **Acceptance (M7):** public URL works for a stranger with no setup.

### Post-launch (v1.1)
Read-only Postgres connector with scheduled refresh, multi-sheet Excel, dashboard-level narrative summary, public benchmark page.

---

## 4. Targets (held-out test set, from PLAN_v2)
≥ 85% execution accuracy on answerable questions · ≥ 90% correct on unanswerable/injection · ≥ 97% verifier precision ·
p50 time-to-first-chart < 6 s, p95 < 15 s · cost ≤ $0.02/answer.

## 5. Cut line and non-negotiables
Cut in this order if behind: (1) DuckDB-WASM, (2) Why? narration (keep the drivers table), (3) click inspector (chat-only
edits), (4) share links. **Never cut:** evals, the verifier, the sandbox, refraction.
Out of scope for v1: streaming data, multi-source joins, SSO, row-level security, scheduled emails, mobile app, ECharts, pie charts.

## 6. Open questions
- Next phase is P6 (hardening). **Owner action still needed:** create the Supabase project (P4 prerequisites step 1) and do a
  manual sign-in pass; until then the app runs in dev mode.
- **Database decision (owner):** develop on the default local SQLite file with the sample/mock datasets until the last phase (P7); switch to Postgres then by setting `REFRACT_DATABASE_URL` (no code change; CI already runs the suite on Postgres). A host Postgres on :5432 with different credentials breaks a Postgres URL, so leave it unset until then.
- Check the new CI (Postgres service, `alembic check`, e2e job, why eval step) on GitHub; the Why eval step runs ~40 s.
- Run the held-out `test` splits (ask, edits, why) for the P6 report, and decide whether the Why routine threshold (1.5 typical swings) and
  10% suggestion threshold feel right on real data.
- Re-run the Gemini edit eval to get a clean 22/22 (or the true number) once the free-tier quota resets; then consider whether dashboard-edit
  and ask interpretation can share the cheaper "fast" model.
- ~~Auth provider~~ Decided: Supabase Auth.
- Confirm the Gemini model name/pricing and whether a cheaper "fast" model suffices for routing/judging vs a stronger one for interpretation.
- Hosting: with Supabase providing Postgres, confirm Fly.io + R2 + Vercel and the budget (Neon is dropped).
