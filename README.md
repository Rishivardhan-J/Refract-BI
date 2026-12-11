# Refract BI

*One question in. Every view out.* — an AI-native BI tool: upload a CSV, ask in plain language, get verified charts and dashboards.

Status: **P0 Foundations**, **P1 Ask** and **P2 Refraction + verification** complete (see `docs/PLAN_v2.md` for the roadmap; v1 plan PDF is the original).

## Layout

```
apps/api/        FastAPI + DuckDB sandbox + spec models (Python 3.12, uv)
  src/refract/spec/      Dashboard spec + Query IR (Pydantic) → JSON Schema
  src/refract/sandbox/   SQL validator (sqlglot) + locked-down DuckDB executor
  src/refract/data/      ingest (CSV/Excel→Parquet), profile, semantic layer, IR compiler, chart rules
  src/refract/agent/     LangGraph ask pipeline, interpreters (Gemini / keyword), resumable run streams
  src/refract/api/       HTTP routes (datasets, ask, SSE run events, health)
apps/web/        React + TS + Vite + Tailwind v4, graphite/emerald light+dark theme
packages/spec/   dashboard.schema.json (generated from Pydantic; CI checks drift)
evals/           Result-set eval harness, sample dataset generator, questions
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

## Known limits (P1)

Datasets and runs are file/memory backed (Postgres + checkpointing land with auth); no auth yet; no cleaning,
dashboards or multi-turn refinement yet. Answers take ~6 s (p50) with Gemini because verification adds an LLM call.

## Next (P3)

Cleaning recipes: typed ops, reviewed and reversible, replayed on re-upload.
