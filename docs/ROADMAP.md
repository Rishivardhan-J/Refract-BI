# Refract BI — Roadmap and Status

Reference file for the remaining phases. Strategy and rationale live in `docs/PLAN_v2.md`; the original plan is the PDF
in the repo root. **This file is the source of truth for status.** Last updated: 2026-12-11 (after P3).

---

## 1. Current status

| Phase | State | Milestone |
|---|---|---|
| P0 Foundations | Done | M0: CI runs an eval against a stub |
| P1 Ask | Done | M1: question → chart end to end; baseline accuracy recorded |
| P2 Refraction + verification | Done | M2: dev accuracy 97% on the Gemini path (target ≥75%); refraction + verifier demoed in tests/evals |
| P3 Cleaning recipes | Done | M3: messy CSV → reviewed clean → re-upload refreshes via recipe replay; every change versioned, logged and undoable |
| P4 Dashboards | **Next** | |
| P5 Why? + suggestions | Not started | |
| P6 Hardening | Not started | |
| P7 Launch | Not started | |

Repo: https://github.com/Rishivardhan-J/Refract-BI (branch `main`). P2 is committed locally (`723733e`); P3 changes are local and uncommitted until you ask for a commit; last CI-green commit is `160898f`.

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
- **Evals** (`evals/`): outcome-based harness (answer / refraction / abstention) driving the real graph; 40 questions
  over `sales` + `logistics` in 9 categories, split 30 dev / 10 held-out `test`; systems `stub` (oracle), `systems:rules`,
  `systems:pipeline` (strict: errors if the LLM silently falls back).
  Metrics: accuracy, clarification P/R, abstention, injection, verifier precision, latency.
- **Infra**: Docker compose (Postgres + API + web, Postgres not yet used), GitHub Actions CI (api + web jobs),
  `run-dev.sh`, spec JSON Schema in `packages/spec` (CI checks drift).
- **Tests**: 76 API tests (P3 adds ops, detection, planning with a mocked reviewer, versioning/undo, semantic carry-over,
  refresh success/refusal/warnings, legacy `meta.json`), 13 web tests.

### Decisions made along the way
- **LLM provider is Google Gemini** (`google-genai`, `GEMINI_API_KEY`, default model `gemini-3.5-flash-lite` via
  `REFRACT_LLM_MODEL`). Switched from the earlier Anthropic assumption. No key → keyword mode (header shows which).
- **Query IR, not SQL, in tiles.** The LLM emits IR; a deterministic compiler produces SQL. Raw SQL is a future escape hatch only.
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
2. **Auth not built.** Provider undecided (Supabase Auth vs Clerk). Everything is single-tenant/local.
3. **Storage is files + memory.** Datasets under `REFRACT_DATA_DIR` (`.data/`), runs in an in-memory dict (lost on
   restart). Postgres is in compose and settings but unused. Needs: metadata tables (Alembic), durable runs, LangGraph
   Postgres checkpointer, object storage (R2/Supabase), upload expiry/deletion.
4. Verifier gaps: no join/fan-out check (no joins yet); filter/semantic mismatches are only caught by the LLM judge;
   the judge uses the same model as the interpreter (consider a different/cheaper one, and measure cost per answer).
5. **Eval set is small**: 40 questions (30 dev / 10 test), 2 datasets; target 250+ with public BIRD/Spider slices.
   Scoring is strict on result-set shape (an extra column fails), which under-reports some correct answers.
6. **Rule interpreter is naive** (keyword matching; ties between metrics resolve arbitrarily). Only a fallback; don't tune it to the eval.
7. Refraction choices persist in `meta.json` (file-backed, atomic write); move to Postgres with the rest of debt #3.
   Runs (and therefore pending refraction choices) are lost on API restart.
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
10. DuckDB views read Parquet lazily, so the sandbox uses `allowed_paths` with `enable_external_access=false`; keep that
    invariant when adding datasets/versions (every readable file must be in the allowlist).

---

## 2. How to run and check (every phase)

```bash
./run-dev.sh                                   # API :8000 + web :5173 (Ctrl-C stops both)
# or two terminals:
cd apps/api && uv sync && uv run uvicorn refract.api.app:app --reload --port 8000
cd apps/web && pnpm install && pnpm dev       # http://localhost:5173

echo 'GEMINI_API_KEY=...' > apps/api/.env      # optional; restart API. Header shows "Gemini on" vs "keyword mode"

cd apps/api && uv run ruff check . && uv run pytest -q
cd apps/web && pnpm typecheck && pnpm test
cd evals && uv run --project ../apps/api python make_datasets.py    # once
cd evals && uv run --project ../apps/api python run.py --system systems:rules      # keyword baseline
cd evals && uv run --project ../apps/api python run.py --system systems:pipeline   # Gemini path (needs key)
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

### P4 — Dashboards (~2 weeks)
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
- **Acceptance (M4):** ask → pin → filter → share flow works end to end; e2e Playwright test.

### P5 — "Why?" + suggestions (~1 week)
- **Why? button** on a metric: deterministic contribution/driver analysis across dimensions
  ("−12%: 70% from West / Enterprise"), narrated by the LLM; each claim links to its query.
- **Suggested questions** from the profile (basic version exists in `web/src/lib/suggest.ts`); make smarter.
- **👍/👎 + "what's wrong?"** on every answer card → stored feedback → candidate eval cases after manual triage.
- **Acceptance (M5):** "why did revenue drop?" demo; feedback captured and exportable to evals.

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
- Next phase is P4 (dashboards). It needs persistence, so decide the auth provider and Postgres timing first.
- Auth provider (Supabase Auth vs Clerk) — needed before P4 persistence/sharing and P6.
- Confirm the Gemini model name/pricing and whether a cheaper "fast" model suffices for routing/judging vs a stronger one for interpretation.
- Hosting choice confirmation (Fly.io + Neon + R2 + Vercel) and budget.
