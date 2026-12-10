# Refract BI — Plan v2 (critique + improved implementation plan)

## Context
`Refract_BI_Implementation_Plan.pdf` (v1.0, 8 pages) describes an AI-native BI tool: upload a CSV, describe what you want, and agents clean the data, write SQL and build an interactive dashboard. The repo holds only that PDF; there is no code yet. You asked for a 10x better plan for a world-class product that works for you as owner and for real users.

The v1 plan is solid. Its main ideas are right: the LLM never reads raw data, the dashboard is a JSON spec, humans approve changes, and evals are based on query results. Its weaknesses are its **wedge**, its **architecture for accuracy**, and its **ordering**. The fix is not to add more features. It is to pick one sharp differentiator, rebuild the core so accuracy is designed in rather than prompted in, and do the risky work first.

Assumed constraint, unchanged from v1: one developer, about 12–15 h/week, a 12-week public launch, and free or near-free infrastructure. "10x" means 10x more defensible and correct, not 10x more scope.

---

## 1. Critique of v1: weaknesses that would cause failure

| # | Weakness in v1 | Why it matters |
|---|---|---|
| 1 | **The wedge is "transparency".** Hex, Julius, Databricks Genie, Power BI Copilot and ThoughtSpot all show SQL. | Showing SQL is now the minimum, not a differentiator. Users don't read SQL; they want to know *whether to trust the number*. |
| 2 | **No target user or job-to-be-done.** | Without one you can't prioritize features, write a benchmark or decide UX defaults. |
| 3 | **The LLM writes raw SQL for every tile.** The semantic layer comes late (P4) and is only "memory". | Raw text-to-SQL is the #1 source of confident wrong answers. Filters and cross-filters can't compose with free-form SQL strings, because the spec doesn't say how a global filter gets injected into `"query": "SELECT …"`. |
| 4 | **Ambiguity is ignored.** | Most wrong answers come from a misread question, not bad SQL: "revenue" (gross or net?), "last year" (calendar or fiscal?), "by date" (order or ship?). |
| 5 | **Evals are scheduled last (P5), even though they're called "never cut".** | You'd build 10 weeks of agents blind. Evals have to drive development from week 1. |
| 6 | **The 50-question benchmark is self-written.** | It's too small, it will overfit, and nothing is held out. An 85% score on it means nothing to a reviewer. |
| 7 | **Five sequential agents** (profiler → cleaner → semantic → planner → viz). | That's slow (<10 s is unrealistic with 4–6 serial LLM calls), expensive and brittle. Profiling and most viz choices should be deterministic code. |
| 8 | **The cleaner writes free-form SQL transforms.** | These are hard to review, test or reapply. They should come from a library of typed operations. |
| 9 | **No refresh story.** | "Come back next week with the new export" is *the* retention loop. v1 dashboards are one-shot artifacts. |
| 10 | **Security is under-specified for DuckDB.** | DuckDB can `read_csv('/etc/passwd')`, `ATTACH`, `COPY TO`, `INSTALL httpfs` and call URLs. "Only SELECT" doesn't stop table functions. Prompt injection can also hide in **column names**, not just cells. The Postgres connector needs SSRF and credential handling. |
| 11 | **The free-tier deploy (Render/Fly autoscale off) has cold starts and SSE on sleeping dynos.** | The live demo will fail its "<10 s" promise the first time a recruiter clicks it. |
| 12 | **Two chart renderers** (Vega-Lite plus ECharts fallback). | That's double the surface. The LLM should target a tiny house grammar, not full Vega-Lite. |
| 13 | **Agent runs aren't durable.** | A dropped SSE connection or a restart loses the run. There's no checkpointing or resumable stream. |
| 14 | **No user feedback loop.** | Nothing captures "this chart was wrong", so the product can't improve and the eval set never grows from real usage. |
| 15 | **"Insights" is a stretch goal.** | "Why did X change?" is the highest-value BI question and can be answered mostly with deterministic statistics. That makes it low risk and high wow. |

---

## 2. Product vision and differentiation

**Who it's for:** "spreadsheet-bound operators". These are founders, ops and finance leads, and analysts at small teams with no data team. They have CSV or Excel exports and a Postgres database, and ask the same questions every week.

**Job-to-be-done:** "Give me a number I can defend in a meeting, and update it next week without redoing the work."

**Wedge: verified answers through refraction.** This lives up to the name: one question goes in and every interpretation comes out.
1. **Refraction (ambiguity surfacing).** When a question has more than one reasonable reading, Refract shows the 2–3 interpretations side by side as small previews ("Gross revenue by order month" vs "Net revenue by ship month"). The user picks one, and the choice is remembered in the semantic layer. No competitor does this as a first-class UX.
2. **Verification badge on every number.** An independent check re-derives each result a second way: totals reconcile, row counts make sense, the join fan-out check passes, and units match. Every chart shows **Verified ✓ / Caveat ⚠ / Unverified**, with a plain-English reason.
3. **Living dashboards.** Cleaning becomes a **recipe**. A new upload with the same shape replays the recipe, checks its data contract (schema, types, row-count drift) and refreshes the dashboard, flagging anything that broke.
4. **"Why?" button on any metric.** Deterministic contribution and driver analysis across dimensions ("−12% revenue: 70% from West region, Enterprise segment"), narrated by the LLM. Each claim links to its query.

**Positioning line:** *"The AI analyst that shows its work, asks when it's unsure, and checks its own math."*

**North-star metric:** the % of answers the user accepts without correction (target ≥ 80%). Supporting metrics: time-to-first-verified-chart for a new user (< 60 s, including upload), and week-2 return rate for users who saved a dashboard.

---

## 3. Features and UX

**Core loop: Ask → Pin → Refresh**
- **Ask (exploration thread).** This is a notebook-like chat in which each answer is a card containing the chart, the verification badge, an "Explain" panel (plain-English description of the logic, with SQL behind a toggle) and actions (Refine, Why?, Pin).
- **Pin.** Moves a card onto a dashboard. Dashboards are grids of pinned cards plus global filters.
- **Refresh.** Upload a new file, or the connector syncs, and the recipe replays and the dashboards update. A diff banner says what changed.

**UX upgrades over v1**
- Zero-friction onboarding: 3 preloaded sample datasets (sales, SaaS metrics, logistics) and **suggested questions generated from the profile**. The first chart appears with no typing.
- Direct manipulation alongside chat. You can click a chart to change the mark, axis or sort through a small inspector. Chat edits and click edits produce the same spec patch.
- A command bar (⌘K), keyboard-first navigation and a visible undo/redo history.
- A cleaning review screen: each proposed operation shows the affected row count, a before/after sample and approve/reject controls. You can also choose "Approve all safe operations".
- Trust surfaces: data freshness, the dataset version, the definition of every metric on hover, and an "Assumptions" list on each card.
- 👍/👎 plus a "what's wrong?" form on every card. This feeds the eval set (§6).
- Accessibility: WCAG AA contrast, keyboard access to every action, charts with a table fallback and aria descriptions. Dashboards are viewable on mobile but read-only.
- Sharing: a signed read-only link that snapshots the data version, and export to PNG/CSV.

**Explicitly cut from v1:** ECharts, pie charts (use bars), scheduled emails, SSO, row-level security, multi-source joins and real-time data.

---

## 4. Architecture

### Key change: a Query IR plus a deterministic compiler
The LLM never writes the final SQL by default. It emits a **typed Query IR**:
```json
{ "metrics": ["revenue"], "dimensions": ["order_month", "region"],
  "filters": [{"field":"order_date","op":"between","value":["2025-01-01","2025-12-31"]}],
  "sort": [{"by":"revenue","dir":"desc"}], "limit": 50, "time_grain": "month" }
```
- A **compiler** (Python, built on sqlglot) turns IR plus the semantic layer into DuckDB SQL. The SQL is correct by construction: joins come from declared relationships, aggregations come from metric definitions, and filters compose.
- **Escape hatch:** for questions the IR can't express (window functions, cohorts), the agent may write raw SQL. The guarded validator checks it, and the result is marked "custom SQL" with a lower default confidence.
- Dashboard tiles store **IR, not SQL**. Global filters and cross-filters are IR merges, so the "how do filters inject into SQL" gap disappears.
- The semantic layer, with its metrics, dimensions, entities, synonyms and time columns, is built in **week 3**, not week 9. It is auto-inferred at profile time and confirmed by the user.

### Runtime topology
```
React (Vite/TS) ── REST + SSE (resumable, Last-Event-ID) ── FastAPI API
                                                    │
                       Postgres (app DB + job queue + LangGraph checkpointer)
                                                    │
                    Worker process(es): agent graph + query sandbox
                     ├─ DuckDB (per-request subprocess, locked config)
                     └─ Object storage (raw / versioned Parquet / recipes)
Browser: DuckDB-WASM over the aggregated result Arrow → instant cross-filter
Observability: OpenTelemetry → Langfuse (LLM) + Sentry (errors) + PostHog (product)
```
- **Durable runs:** an agent run is a row in Postgres, and LangGraph's Postgres checkpointer stores its state. SSE replays from `Last-Event-ID`, so a refresh or dropped connection resumes the run. The job queue uses Postgres (`procrastinate` or `SKIP LOCKED`) rather than Redis, which means one fewer service.
- **Caching:** results are cached by `(dataset_version, compiled_sql_hash)`. IR is cached by `(semantic_layer_version, normalized_question)`. LLM prompt caching is used for the schema and semantic-layer context.
- **Client-side interactivity:** tiles return Arrow. Cross-filtering among already-loaded aggregates runs in DuckDB-WASM, which takes 0 ms and needs no server round trip. Only new IR goes to the server.
- **Charts:** a house chart grammar (about 8 marks: bar, line, area, scatter, KPI, table, histogram, heatmap) that compiles to Vega-Lite. The LLM picks from a small, validated enum, and a deterministic rule engine provides defaults (time on x → line, and so on).
- **Hosting:** a single always-on Fly.io machine (API plus worker) with a volume for the DuckDB cache, Neon Postgres, Cloudflare R2 for storage (no egress fees), and Vercel for the web app. That avoids cold starts at about $5–10/month.

---

## 5. AI and agent design
Replace "5 agents" with **one orchestrator graph that mixes deterministic nodes and LLM nodes**:

| Step | Type | Model tier |
|---|---|---|
| Profile (types, stats, PII scan, candidate semantic model) | Deterministic (DuckDB/Polars) | — |
| Semantic inference (name metrics/dims, synonyms) | LLM, once per dataset version | Strong |
| Route (question / refine / why / clean) | LLM, structured | Small/fast |
| **Interpret → N candidate IRs + ambiguity score** | LLM, structured | Strong |
| Compile + validate + execute | Deterministic | — |
| **Verify** (reconcile totals, fan-out check, sanity bounds, LLM judge on "does the result answer the question?") | Mostly deterministic, plus a small LLM judge | Small |
| Repair loop (max 2) on compile, execute or verify failure | LLM | Strong |
| Chart choice + title | Rules, with LLM only for title/annotation | Small |
| Cleaning plan → typed ops (`parse_date`, `cast_currency`, `trim`, `map_values`, `dedupe`, `fill_null`, `split`…) | LLM selects ops; execution is deterministic | Strong |
| Why/drivers | Deterministic contribution analysis + LLM narration | Small |

- **LLM provider: Google Gemini** (`google-genai`, `GEMINI_API_KEY`; changed from the earlier Anthropic assumption). **Model routing** is provider-agnostic, with structured outputs everywhere and per-node model config so evals can compare cost and accuracy.
- **Memory:** user-confirmed interpretations and corrections update the semantic layer (synonyms, defaults like "revenue = net"). This is the personalization moat.
- **Abstention:** if the confidence or ambiguity score is below the threshold, the system asks a clarifying question or shows the refraction view. It doesn't guess.
- **Budgets:** each run has hard caps on tokens, steps and wall-clock time. Target ≤ $0.02 per answer and ≤ $0.10 per generated dashboard.

---

## 6. Quality: eval-driven development from week 1
- **Benchmark tiers:**
  - (a) A **public slice**: 100 questions adapted from BIRD mini-dev and Spider 2.0-lite, for external credibility.
  - (b) An **in-house set**: 150 questions over the 3 sample datasets, tagged by category (aggregation, time, top-N, ratio, ambiguous, unanswerable, injection).
  - (c) A **cleaning set**: synthetic dirty datasets with injected errors.
  - The split is **dev 70% / held-out test 30%**. Test numbers are only published at milestones.
- **Metrics:** execution accuracy (result-set match with tolerance), **clarification precision and recall** (asking when it should and not when it shouldn't), abstention correctness on unanswerable questions, verifier precision (what share of "Verified" answers are actually right; target ≥ 97%), p50/p95 latency and cost per answer.
- **CI:** a 30-question smoke subset runs on every PR that touches agents or prompts, with a cached-LLM replay mode where possible. The full suite runs nightly, and results go to a tracked JSON file plus a README badge.
- **Flywheel:** 👎 feedback plus the corrected answer becomes a candidate eval case after a manual triage step.

**Targets for launch** (on the held-out test set): ≥ 85% execution accuracy on answerable questions, ≥ 90% correct handling of unanswerable and injection questions, ≥ 97% verifier precision, p50 time to first chart < 6 s with p95 < 15 s.

---

## 7. Performance, security and reliability
**Performance**
- Stream progress: interpretation is shown at about 1.5 s, the chart skeleton at 3 s and the result at under 6 s.
- Parallelize: tiles in a generated dashboard run concurrently.
- Convert uploads to Parquet with zone maps, and pre-compute the profile once per version.
- Results are capped at 10k rows to the client, aggregated server-side, with a "download full result" action.
- Load test (Locust): 20 concurrent users, 1M-row datasets, with p95 tracked.

**Security**
- DuckDB sandbox:
  - Runs in a separate subprocess with `enable_external_access=false`, `autoinstall/autoload_known_extensions=false` and `lock_configuration=true`, plus memory and thread limits and a statement timeout.
  - The sqlglot AST check allowlists statement types *and functions*, so it denies `read_*`, `glob`, `ATTACH`, `COPY`, `INSTALL`, `LOAD` and `PRAGMA`.
  - Only the dataset's Parquet views are registered.
- Prompt-injection defense: cell values **and column names** are quoted or escaped in prompts and marked as untrusted. The LLM's output is only IR or validated ops, so injection can't produce arbitrary actions.
- Postgres connector:
  - The read-only role is verified on connect, along with `statement_timeout` and required SSL.
  - An SSRF guard blocks private IP ranges.
  - Credentials are encrypted with envelope encryption (libsodium sealed box, key in an env secret) and never logged.
- PII: profiling flags emails, phones and names. A per-dataset "don't send samples to LLM" toggle defaults to ON for flagged columns.
- Auth and tenancy: managed auth (Supabase Auth or Clerk), every query scoped by `workspace_id`, signed share links with expiry, and rate limits per user and IP.
- Data rights: a "delete dataset and all versions" option that is actually enforced, 30-day expiry for demo uploads, and a short privacy note.

**Reliability**
- Idempotent job handlers, checkpointed runs and resumable SSE.
- Health checks, structured JSON logs with run_id/trace_id, and Sentry alerts.
- A graceful-degradation ladder: strong model fails → fallback provider → "show me the closest verified answer" plus an honest error.

---

## 8. Roadmap (12 weeks, risk first; every milestone can be demoed)

| Wk | Phase | Key work | Milestone |
|---|---|---|---|
| 1 | **P0 Foundations + eval skeleton** | Monorepo (pnpm + uv), CI, Docker compose, sample datasets, **eval harness + 40 seed questions**, spec/IR schemas v0 (Pydantic → JSON Schema → Zod codegen) | M0: CI runs an eval against a stub |
| 2–3 | **P1 Ask, verified** | Upload → Parquet → deterministic profile; semantic model inference; IR → compiler → sandboxed DuckDB; answer card with chart, Explain and SQL; resumable SSE | M1: question → correct chart; baseline accuracy published |
| 4–5 | **P2 Refraction + verification** | Multi-interpretation view, ambiguity scoring, clarifications saved to the semantic layer, verifier and badges, repair loop, raw-SQL escape hatch | M2: accuracy ≥ 75% dev; clarification UX demo |
| 6–7 | **P3 Cleaning recipes** | Typed op library, review UI with diffs, versioning and undo, recipe replay on re-upload, data-contract checks | M3: messy CSV → reviewed clean → re-upload refreshes automatically |
| 8–9 | **P4 Dashboards** | Pin cards, grid layout, global filters as IR merges, DuckDB-WASM cross-filter, chat and inspector spec patches with history, share links | M4: full ask → pin → filter → share flow |
| 10 | **P5 Why? + suggestions** | Contribution/driver analysis, suggested questions from the profile, 👍/👎 capture | M5: "why did revenue drop?" demo |
| 11 | **P6 Hardening** | Security review of the sandbox, rate limits and budgets, load test, Sentry, PostHog, a11y pass, held-out eval run | M6: launch-ready; targets met or documented |
| 12 | **P7 Launch** | Fly/Neon/R2/Vercel prod, README (architecture, eval table, cost per answer, limitations), 90 s demo video, write-up post | M7: public launch |

**Cut line, in order, if behind:**
1. DuckDB-WASM (fall back to server-side filtering)
2. The Why? narration (keep the drivers table)
3. Inspector UI (chat-only edits)
4. Share links

**Never cut:** evals, the verifier, the sandbox, refraction.

**Post-launch v1.1 (weeks 13–16):** read-only Postgres connector with scheduled refresh, Excel multi-sheet support, a dashboard-level narrative summary, and a public benchmark page.

### Updated risk register (additions to v1)

| Risk | Mitigation |
|---|---|
| IR too restrictive for real questions | Raw-SQL escape hatch with stricter validation; track how often it's used and expand the IR from the data |
| Over-asking clarifications annoys users | Clarification precision is an eval metric; remembered choices; a default-interpretation threshold |
| Verifier false confidence | Measure verifier precision separately; "Verified" requires both deterministic checks and the judge |
| Demo-day outage | Always-on machine, a status check in CI, and a pre-recorded fallback video |

---

## 9. Deliverables when you approve this plan
1. `Refract_BI_Implementation_Plan_v2.md` in the repo root, containing the full improved plan above, expanded with spec/IR JSON Schema examples and the repo layout (`apps/web`, `apps/api`, `packages/spec`, `evals/`).
2. `Refract_BI_Implementation_Plan_v2.pdf`, rendered in the same visual style as v1 (dark cover, emerald accents, tables, architecture diagram, Gantt chart).
3. The original v1 PDF is left untouched.

## Verification
- Every v1 weakness in §1 maps to a specific fix in §2–§8. I'll cross-check the table row by row.
- The roadmap fits about 12 weeks × 13 h ≈ 160 h. I'll sanity-check the hour estimates per phase and confirm the cut line keeps M4 reachable at 70% capacity.
- I'll check that the rendered PDF opens, all pages render, and the diagrams and tables are legible.
