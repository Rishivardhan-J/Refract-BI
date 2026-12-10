# Refract BI

*One question in. Every view out.* — an AI-native BI tool: upload a CSV, ask in plain language, get verified charts and dashboards.

Status: **P0 Foundations** and **P1 Ask** complete (see `docs/PLAN_v2.md` for the roadmap; v1 plan PDF is the original).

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
cd apps/api && uv run python ../../evals/make_datasets.py && uv run python ../../evals/run.py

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
`interpret (Gemini structured output, or keyword fallback) → compile IR to SQL → validate → sandboxed DuckDB → chart rules → answer card`.
Progress streams over SSE (`/api/runs/{id}/events`, resumable via `Last-Event-ID`).

**LLM mode:** set `GEMINI_API_KEY` before starting the API (get one at https://aistudio.google.com/apikey).
Without it the app runs in keyword mode; the UI header shows which mode is active. The model is
`REFRACT_LLM_MODEL` (default `gemini-2.5-flash`; change it if Google has retired or renamed it).

**Baseline eval (keyword mode):** `cd evals && uv run --project ../apps/api python run.py --system systems:rules` → 5/6.
Use `--system systems:pipeline` to score the LLM path.

## Known limits (P1)

Datasets and runs are file/memory backed (Postgres + checkpointing land with auth); no auth yet; verification badges
show "Unverified" until P2; no cleaning, dashboards or multi-turn refinement yet.

## Next (P2)

Refraction (multiple interpretations), the verifier and badges, repair loop, raw-SQL escape hatch.
