# Refract BI

*One question in. Every view out.* — an AI-native BI tool: upload a CSV, ask in plain language, get verified charts and dashboards.

Status: **P0 Foundations** through **P7a UI/UX polish** complete (P6 hardening; P7b go-live is next) (see `docs/PLAN_v2.md` for the roadmap; v1 plan PDF is the original).

## Layout

```
apps/api/        FastAPI + DuckDB sandbox + spec models (Python 3.12, uv)
  src/refract/spec/      Dashboard spec + Query IR (Pydantic) → JSON Schema
  src/refract/sandbox/   SQL validator (sqlglot) + locked-down DuckDB executor
  src/refract/data/      ingest (CSV/Excel→Parquet), profile, semantic layer, IR compiler, chart rules,
                         versioned store (undo/redo, recipes, refresh)
  src/refract/data/clean/ typed cleaning ops + deterministic issue detection
  src/refract/agent/     LangGraph ask pipeline, interpreters (Gemini / keyword), durable resumable run streams
  src/refract/db/        SQLAlchemy models, Alembic migrations (packaged), engine (Postgres or SQLite)
  src/refract/dashboards/ dashboard store (versioned specs), tile evaluation, filters, chat edits, share links, diffs
  src/refract/spec/patch.py  typed spec patches: the only way a dashboard changes
  src/refract/analysis/  Why? driver analysis, narration (grounded), suggested questions
  src/refract/feedback/  👍/👎 store, triage, export to eval format
  src/refract/api/       HTTP routes (datasets, ask, why, runs, dashboards, feedback, public share), JWT auth
apps/web/        React + TS + Vite + Tailwind v4, graphite/emerald light+dark theme
packages/spec/   dashboard.schema.json (generated from Pydantic; CI checks drift)
evals/           Result-set eval harness, sample dataset generator, questions; evals/cleaning/, evals/why/, evals/dashboard_edits/
docker-compose.yml, .github/workflows/ci.yml
```

## Setup

Prerequisites: Python 3.12+ via [uv](https://docs.astral.sh/uv/), Node 22+, pnpm, Docker (optional).

```bash
# Everything at once (starts Postgres via Docker if available, else a local SQLite file)
./run-dev.sh                                  # API :8000 + web :5173
# If something else already uses port 5432:  REFRACT_PG_PORT=5433 ./run-dev.sh

# ...or by hand
cd apps/api && uv sync && uv run pytest       # tests run on SQLite; REFRACT_TEST_DATABASE_URL=postgresql://... for Postgres
uv run uvicorn refract.api.app:app --reload --port 8000   # uses a local SQLite file unless REFRACT_DATABASE_URL is set; migrates on start
cd apps/web && pnpm install && pnpm dev       # http://localhost:5173, proxies /api to :8000
cd apps/web && pnpm exec playwright install chromium && pnpm e2e   # browser test: ask -> pin -> filter -> share

# Evals (M0: runs against a stub that answers with reference SQL)
cd apps/api && uv run python ../../evals/make_datasets.py && uv run python ../../evals/run.py --split all

# Regenerate spec artifacts after editing apps/api/src/refract/spec/dashboard.py
cd apps/api && uv run python -m refract.spec.export_schema
cd ../web && pnpm gen:spec

# Everything via Docker (Postgres + API + web on :5173)
docker compose up --build
```

## Design notes

- The LLM never reads raw data; tiles store a typed **Query IR**, not SQL (compiler arrives in P1).
- The sandbox allows a single SELECT over registered datasets only; DuckDB is locked
  (`enable_external_access=false` with an exact-path allowlist, `lock_configuration=true`).
- Tests: `pytest` (sandbox attacks, spec, API), `vitest` (Zod spec), CI also runs the eval smoke.

## How a question flows (P1)

`upload → Parquet → profile → inferred semantic layer` then per question:
`interpret (Gemini structured output, or keyword fallback) → [refract if ambiguous] → compile IR to SQL → validate →
sandboxed DuckDB → verify → chart rules → answer card`, with up to 2 automatic repairs on failure.

**Refraction:** when a question has several reasonable readings (e.g. "average by region": amount or quantity?) the
app shows 2–3 small previews side by side; your pick is remembered and not asked again.
**Verification:** every answer is re-checked (group totals reconcile to the overall total, values are within what
the data allows, no silent truncation, optional LLM judge) and badged Verified / Caveat / Unverified with the reason.
**Custom SQL:** for questions the typed IR can't express (windows, ranking within groups) the model may write SQL; it
goes through the same sandbox validator and is badged "Custom SQL" (never better than Caveat).
Progress streams over SSE (`/api/runs/{id}/events`, resumable via `Last-Event-ID`).

**LLM mode:** set `GEMINI_API_KEY` before starting the API (get one at https://aistudio.google.com/apikey).
Without it the app runs in keyword mode; the UI header shows which mode is active. The model is
`REFRACT_LLM_MODEL` (default `gemini-3.5-flash-lite`; change it if Google has retired or renamed it).

**Evals:** `cd evals && uv run --project ../apps/api python run.py --system systems:rules` (keyword baseline, dev split) or
`--system systems:pipeline` (Gemini; needs a key). `--split test` is the held-out set: use it for milestone reports only.
Latest dev results are in `docs/ROADMAP.md`.

## Cleaning (P3)

Open the **Clean** tab and press *Find issues*. Refract proposes a short, ordered list of **typed** steps (`parse_date`,
`cast_numeric`, `trim`, `map_values`, `fill_null`, `dedupe`, `split_column`, `rename`, `drop_column`). Each shows how many
rows it touches, real before → after examples, and whether it is **Safe** (lossless and unambiguous) or **Needs review**
(typo merges, ambiguous day/month dates, filling blanks, anything that would turn a value into an empty cell).

- Detection is deterministic code. Gemini, when configured, only reviews the plan from the profile; it never sees raw
  rows, never writes SQL, and anything it proposes is re-validated as a typed op. Only an op identical to a safe
  deterministic detection can be marked Safe.
- Approved steps each become a **version** (`v1`, `v2`, …). Nothing is edited in place: *Undo/Redo* move the head, and the
  History panel is the transform log. *Export recipe* downloads the ops, the data contract and the log as JSON.
- **Refresh:** *Upload new version* replays the recipe on a new export of the same report, first checking the data
  contract (missing columns refuse the refresh and change nothing; new columns, type changes and big row-count changes
  warn). The report shows what was replayed and how many rows changed.
- What you taught the semantic layer (confirmed metrics, learned synonyms, remembered refraction choices) is kept across
  versions as long as it still compiles. Answers show the data version they were computed on.

**Cleaning evals:** `uv run --project apps/api python evals/cleaning/run_cleaning.py --system rules` (add
`--system pipeline` for the Gemini-reviewed plan). Seeded dirty variants of the sample data are scored for detection
recall/precision, fix rate and collateral changes. Results are in `docs/ROADMAP.md`.

## Dashboards (P4)

**Ask → Pin → Refresh.** Press **Pin** on an answer to put it on a dashboard (or start a new one). A tile stores the
answer's *query IR*, not SQL, so it stays refreshable and can be re-filtered; answers built from custom SQL can't be pinned.

- **Edit three ways, one undo history.** Drag/resize the grid; click *Edit* on a tile for the settings panel (title,
  chart type, measures, grouping, date grain); or type to the dashboard: *"make chart 2 a line"*, *"only 2025"*,
  *"only West"*, *"remove chart 3"*, *"rename chart 1 to …"*, *"show chart 2 by quarter"*, *"add average amount by
  region"* (that last one runs a normal ask, with refraction and verification, and offers to add the answer). All of
  these become typed **spec patches**; there is no patch that carries SQL, and a patch that wouldn't compile is refused
  with the reason. *Undo/Redo* move through every version.
- **Filters.** Add global filters (categorical or date range); they merge into each tile's query as IR filters and
  apply on top of a tile's own filters. Tiles that lack the field say so instead of silently ignoring it. *Save as
  default* makes the current values the starting point. **Cross-filtering:** click a bar to filter the other charts
  (the clicked chart keeps all its bars); click it again to clear.
- **Trust.** Every tile re-runs the deterministic verifier (reconciliation, bounds, truncation) and shows its badge, row
  count and, when relevant, why a filter was skipped. A tile broken by a data change shows its own error; it never takes
  the dashboard down and can be fixed or removed. Charts have a *Data* toggle (a table alternative) and CSV/PNG export.
- **What changed.** When the data behind a dashboard moves (a refresh from the Clean tab, cleaning, undo), a banner
  shows the dataset history since you last looked, the refresh report's warnings, and each chart's before → after.
  *Got it* acknowledges it.
- **Share links.** *Share* creates a read-only link (1–90 days) to a **frozen snapshot**: a copy of the data and the
  dashboard as they are now, so later edits, cleaning or undo never change what the link shows. Viewers need no account,
  can use the dashboard's own filters and click-to-filter, but can't slice by columns the dashboard doesn't show. Only a
  hash of the token is stored; the link is shown once. Links expire and can be revoked.

**Chat-edit evals:** `uv run --project apps/api python evals/dashboard_edits/run_edits.py --system rules|pipeline`
scores the *resulting spec* (and whether impossible requests are refused). Results are in `docs/ROADMAP.md`.

## Why? (P5)

Ask **"Why did revenue drop?"** (or press **Why?** on an answer or a dashboard tile). Refract compares the last *complete* period
with the one before it (an unfinished month is left out and says so) and breaks the change down by every category:

- **Deterministic.** Every number is a normal query through the compiler and the sandbox. Segment changes must add up to the total
  change (checked; if they don't, the result is marked Unverified). A segment stands out by how much more of the change it carries
  than its share of the base; Refract then looks inside it ("West → Enterprise") and at what's left outside it. Averages are split into
  mix and rate; counts and sums add up exactly; distinct counts are listed without shares and flagged.
- **Honest about noise.** If the change is inside the metric's own usual period-to-period swing, it says so and names no cause. If you
  asked about a drop and the number actually rose, it says that first.
- **Every sentence links to its query.** The numbered chips under the text reveal the SQL. With a Gemini key the model only rephrases
  the computed claims, and a sentence that quotes a number the claims don't contain is dropped (the template wording is used instead).
- The **retail** sample has a planted story (West / Enterprise collapses in Nov 2025; Dec 2025 is only partly present) to try it on.

**Suggested questions** come from the data (trend at a sensible grain, breakdowns, top-N, a second measure, and a "Why did X drop?"
only if the metric really moved ≥ 10%); each answer also offers follow-ups.

**Feedback.** 👍/👎 under every answer and Why? result (👎 asks what was wrong). The **Feedback** tab is a triage inbox: say what the
right behaviour was (corrected SQL is checked and run against your data), accept, and **Export accepted for evals** to get cases in the
`evals/questions.json` format. Nothing is added to the eval set automatically.

**Why? eval:** `uv run --project apps/api python evals/why/run_why.py --system rules|pipeline` scores driver analysis on seeded datasets
with planted causes (including noise-only controls and a partial-month trap). Results are in `docs/ROADMAP.md`.

## Accounts and data (P4 prerequisites)

Metadata lives in **Postgres** (SQLAlchemy + Alembic; migrations run on API start, `uv run python -m refract.db.migrate up|down`
by hand). Parquet stays on local disk behind a small `Storage` seam (object storage is P7); only keys are in the database.
SQLite works for zero-setup local runs and tests. To bring in datasets from before this version:
`uv run python -m refract.db.import_legacy`.

**Auth is pluggable and verified offline** (standard JWT bearer tokens, so leaving Supabase is configuration):

| Mode | Turn it on with | Behaviour |
|---|---|---|
| dev (default) | nothing | one local user; the API logs a warning; refuses to start if `REFRACT_ENV=production` |
| JWKS | `REFRACT_AUTH_JWKS_URL` | Supabase asymmetric signing keys (RS256/ES256/EdDSA) |
| secret | `REFRACT_AUTH_JWT_SECRET` | HS256 shared secret (Supabase legacy secret) |

Every dataset, run, dashboard and share link belongs to a workspace derived from the token's `sub`; another user's id
behaves exactly like a missing one (404, never 403). For the web sign-in screen set `VITE_SUPABASE_URL` and
`VITE_SUPABASE_ANON_KEY` (the *anon* key only). See `.env.example`. On a Supabase database you can also apply
`apps/api/src/refract/db/supabase_rls.sql` (deny-all row-level security as defence in depth).

## Security, privacy and limits (P6)

Full notes in [`docs/SECURITY.md`](docs/SECURITY.md). In short:

- **Queries are sandboxed three ways:** an allowlist validator, a locked DuckDB connection that can only see the dataset's own
  Parquet files, and a separate worker process that is killed (not asked nicely) when a query overruns.
- **The model is never trusted.** Data enters prompts only as escaped JSON (no cell value or column name can close a prompt tag);
  the model's output is validated by deterministic code.
- **Personal data** (emails, phones, names, ...) is flagged on upload and its example values are never sent to the AI unless
  you switch that on per column (Profile panel).
- **Costs are capped and shown:** each answer has a budget (default $0.02), each workspace a daily cap, and every answer shows
  what it cost. Over budget, the app falls back to keyword mode and says so.
- **Rate limits** on questions, uploads, feedback and public share links; 429 with `Retry-After`.
- **Your data is deletable:** *Delete* on a dataset removes its versions, dashboards, share links (and snapshot files), runs and
  feedback. `REFRACT_DATASET_TTL_DAYS` expires uploads; `python -m refract.maintenance` sweeps leftovers.
- **Runs survive crashes:** a run whose worker died is claimed by another and re-run from its stored request.
- **Operations:** JSON logs with request/run ids (`REFRACT_LOG_FORMAT=json`), `/api/health` (liveness) and `/api/ready`
  (database, storage, sandbox), optional Sentry (`pip install sentry-sdk`, set `SENTRY_DSN`).
- **Accessibility:** automated axe-core scans of every main screen in light and dark run in CI (`apps/web/e2e/a11y.spec.ts`);
  dialogs trap and restore focus, tabs follow the WAI-ARIA keyboard pattern, there is a skip link, charts have a table
  alternative, and reduced-motion is respected.

**Load test:** `evals/load/` (`make_big.py` writes 1M rows; `run_load.py` or `locustfile.py` drive 20 concurrent users).

## Known limits

Single API process for dataset mutations on SQLite (Postgres adds a cross-process lock). Rate-limit counters and the tile cache
live in process memory (right for the one-machine deployment planned for P7). Dragging tiles is mouse/touch only; the tile
settings panel is the keyboard path. Share links copy the data file (swept when expired or revoked). Every dataset version is a
full Parquet copy and all versions stay reachable by undo, so heavy cleaning on large files uses disk until the dataset is
deleted or expires. Numeric range filters and multi-dashboard cross-filters aren't built. In keyword mode a question that names a
value ("... in the West") can be answered without the filter and still show "Verified" (the AI judge catches this; keyword mode
cannot), so trust keyword-mode badges less. Why? compares calendar periods only (no fiscal calendars or year-over-year),
explains the latest period from the button, and only recognises "why" phrasings like *why did…*, *what drove…*, *explain…*.
Cost figures use configurable price estimates, not your provider's invoice.

## First run (P7a)

With no data loaded the app opens on a short welcome: what Refract does, five **sample datasets** (retail with a planted "why" story, sales, logistics, a messy export for the
Clean tab, and a SaaS list with names/emails/phones that shows the personal-data panel) and a **60-second tour** that works offline in keyword mode. A one-line "next step"
strip guides ask -> pin -> dashboard and can be dismissed. Failures are explained in plain words (rate limits, bad files, an API that is down, a spent AI budget). In keyword
mode a value named in the question ("total amount in the West") becomes a filter, and an answer that ignored a named value is badged *Caveat*. "Filter by value" on a dashboard
tile is the keyboard route to cross-filtering.

## Next (P7b)

Launch: production deploy (always-on API, Postgres, object storage, hosted web), README architecture diagram and eval table,
a short demo video. See `docs/ROADMAP.md`.
