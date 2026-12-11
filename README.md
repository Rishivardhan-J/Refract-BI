# Refract BI

*One question in. Every view out.* — an AI-native BI tool: upload a CSV, ask in plain language, get verified charts and dashboards.

Status: **P0 Foundations**, **P1 Ask**, **P2 Refraction + verification** and **P3 Cleaning recipes** complete (see `docs/PLAN_v2.md` for the roadmap; v1 plan PDF is the original).

## Layout

```
apps/api/        FastAPI + DuckDB sandbox + spec models (Python 3.12, uv)
  src/refract/spec/      Dashboard spec + Query IR (Pydantic) → JSON Schema
  src/refract/sandbox/   SQL validator (sqlglot) + locked-down DuckDB executor
  src/refract/data/      ingest (CSV/Excel→Parquet), profile, semantic layer, IR compiler, chart rules,
                         versioned store (undo/redo, recipes, refresh)
  src/refract/data/clean/ typed cleaning ops + deterministic issue detection
  src/refract/agent/     LangGraph ask pipeline, interpreters (Gemini / keyword), resumable run streams
  src/refract/api/       HTTP routes (datasets, ask, SSE run events, health)
apps/web/        React + TS + Vite + Tailwind v4, graphite/emerald light+dark theme
packages/spec/   dashboard.schema.json (generated from Pydantic; CI checks drift)
evals/           Result-set eval harness, sample dataset generator, questions; evals/cleaning/ = cleaning evals
docker-compose.yml, .github/workflows/ci.yml
```

## Setup

Prerequisites: Python 3.12+ via [uv](https://docs.astral.sh/uv/), Node 22+, pnpm, Docker (optional).

```bash
# API
cd apps/api && uv sync && uv run pytest
uv run uvicorn refract.api.app:app --reload --port 8000

# Web (new terminal) — proxies /api to :8000
cd apps/web && pnpm install && pnpm dev      # http://localhost:5173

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

## Known limits (P3)

Datasets, versions and runs are file/memory backed (Postgres + checkpointing land with auth); no auth yet; no
dashboards or multi-turn refinement yet. Answers take ~6 s (p50) with Gemini because verification adds an LLM call.
A dataset mutation holds one process-wide lock, so this is single-process only.

## Next (P4)

Dashboards: pin answers, filters, chat edits, sharing, refresh with a "what changed" banner.
