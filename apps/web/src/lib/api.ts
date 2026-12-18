import { getToken, sessionExpired } from "./auth";
import { ApiError, friendlyMessage } from "./errors";
import { streamSSE } from "./sse";
import type { QueryIR } from "./spec";

/** Every API call goes through here so it carries the bearer token (when the API requires one). */
export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const t = await getToken();
  const headers = new Headers(init.headers);
  if (t) headers.set("Authorization", `Bearer ${t}`);
  let r: Response;
  try { r = await window.fetch(input, { ...init, headers }); }
  catch { throw new ApiError("network", 0); }  // fetch itself failed: the server is unreachable
  if (r.status === 401 && t) sessionExpired();
  return r;
}
const authHeaders = async (): Promise<HeadersInit> => { const t = await getToken(); return t ? { Authorization: `Bearer ${t}` } : {}; };

export interface ColumnProfile {
  name: string; dtype: string; kind: string; null_count: number; distinct_count: number;
  min: unknown; max: unknown; mean: number | null; top_values: unknown[]; looks_like_id: boolean;
  suggestion: string | null; pii?: string | null;
}
export interface Metric { name: string; label: string; agg: string; column: string | null }
export interface Dimension { name: string; label: string; kind: string; sample_values: string[]; private?: boolean }
export interface CleanOp { op: string; column?: string; [k: string]: unknown }
export interface Sample { column: string; before: unknown; after: unknown; count: number }
export interface OpPreview {
  op: CleanOp; description: string; affected_rows: number; new_nulls: number; rows_before: number;
  rows_after: number; columns_after: string[]; samples: Sample[];
}
export interface PlanItem {
  id: string; op: CleanOp; description: string; rationale: string; kind: string; safe: boolean; preview: OpPreview;
}
export interface Finding { kind: string; column: string; detail: string; count: number }
export interface CleaningPlan { base_version: number; source: string; items: PlanItem[]; findings: Finding[]; notes: string[] }
export interface ContractCheck { name: string; status: "pass" | "warn" | "fail"; detail: string }
export interface RefreshReport {
  ok: boolean; filename: string; checks: ContractCheck[]; ops: { description: string; affected_rows: number }[];
  rows_before: number; rows_after: number;
}
export interface HistoryEntry {
  version: number; kind: "upload" | "op" | "refresh"; description: string; op: CleanOp | null;
  affected_rows: number; row_count: number; created_at: string; filename: string | null; report: RefreshReport | null;
}
export interface Recipe { dataset: string; version: number; ops: CleanOp[]; contract: [string, string][]; contract_rows: number; log: HistoryEntry[] }
export interface Dataset {
  id: string; name: string; table: string; version: number; history: HistoryEntry[];
  profile: { row_count: number; duplicate_rows: number; columns: ColumnProfile[]; sample_rows: Record<string, unknown>[] };
  semantic: { table: string; time_column: string | null; metrics: Metric[]; dimensions: Dimension[] };
  expires_at?: string | null; privacy?: Record<string, boolean>;
}
export interface DatasetSummary { id: string; name: string; rows: number; columns: number }
export interface ChartSpec { mark: string; x?: string | null; y?: string | null; color?: string | null; title?: string | null }
export interface Check { name: string; status: "pass" | "warn" | "fail" | "skip"; detail: string }
export interface Verification { status: "verified" | "caveat" | "unverified"; reason: string; checks?: Check[] }
export interface Usage { calls: number; tokens: number; cost_usd: number; degraded: boolean }
export interface Answer {
  question: string; title: string; chart: ChartSpec; sql: string; explanation: string[];
  assumptions: string[]; confidence: number; source: string; columns: string[]; rows: unknown[][];
  truncated: boolean; timings: Record<string, number>;
  verification: Verification; usage?: Usage; custom_sql?: boolean; repairs?: number; dataset_version?: number; ir?: QueryIR | null;
}
export interface RefractOption {
  label: string; chart: ChartSpec; columns: string[]; rows: unknown[][]; explanation: string[]; assumptions: string[];
}
export interface Refraction { question: string; term: string | null; options: RefractOption[] }
export interface StepEvent { name: string; status: string; label: string }
// ------------------------------ "Why?" (P5) ------------------------------
export interface WhyPeriod { start: string; end: string; label: string }
export interface WhyQuery { label: string; ir: Record<string, unknown>; sql: string }
export interface WhyClaim { id: string; summary: string; queries: WhyQuery[] }
export interface WhySegment {
  dimension: string; value: string; before: number; after: number; delta: number; share: number | null;
  base_share: number | null; excess: number | null; mix: number | null; rate: number | null;
}
export interface WhyDriver {
  claim_id: string; dimension: string; dimension_label: string; value: string; before: number; after: number;
  delta: number; share: number | null; excess: number | null; drill: WhyDriver | null; path: [string, string][];
}
export interface WhyTable { dimension: string; label: string; score: number; segments: WhySegment[] }
export interface WhyResult {
  metric: string; metric_label: string; agg: string; additive: boolean; grain: string;
  current: WhyPeriod; previous: WhyPeriod; before: number; after: number; delta: number; pct: number | null;
  direction: "up" | "down" | "flat"; asked_direction: "up" | "down" | null; routine: boolean; typical_pct: number | null;
  z: number | null; drivers: WhyDriver[]; tables: WhyTable[]; claims: WhyClaim[]; filters_note: string | null;
  assumptions: string[]; notes: string[]; verdict: Verification;
  narration: { text: string; claims: string[] }[]; narration_source: string;
}
export interface WhyEvent { question: string; dataset_version: number; ir: QueryIR; result: WhyResult }
export interface Suggestion { question: string; kind: "headline" | "trend" | "breakdown" | "top" | "compare" | "why"; reason: string }

export type RunEvent =
  | { type: "step"; data: StepEvent }
  | { type: "answer"; data: Answer }
  | { type: "why"; data: WhyEvent }
  | { type: "clarify"; data: { message: string; metrics?: { name: string; label: string }[] } }
  | { type: "refract"; data: Refraction }
  | { type: "error"; data: { message: string } };

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = `${r.status}`;
    try {
      const b = await r.json();
      if (typeof b.detail === "string") msg = b.detail;
      else if (Array.isArray(b.detail)) msg = b.detail.map((d: { msg?: string }) => d.msg).filter(Boolean).join("; ") || msg;
    } catch { /* keep status */ }
    const ra = Number(r.headers.get("Retry-After"));
    throw new ApiError(msg, r.status, ra > 0 ? ra : undefined);
  }
  return r.json();
}

export const getHealth = () => apiFetch("/api/health").then((r) => json<{ status: string; version: string; llm: boolean; auth: "dev" | "jwks" | "secret" }>(r));
export interface SampleInfo { name: string; title: string; description: string; best_for: string }
export const listSamples = () => apiFetch("/api/samples").then((r) => json<SampleInfo[]>(r));
export const listDatasets = () => apiFetch("/api/datasets").then((r) => json<DatasetSummary[]>(r));
export const getDataset = (id: string) => apiFetch(`/api/datasets/${id}`).then((r) => json<Dataset>(r));
export const loadSample = (name: string) => apiFetch(`/api/datasets/sample/${name}`, { method: "POST" }).then((r) => json<Dataset>(r));
export const uploadDataset = (file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return apiFetch("/api/datasets", { method: "POST", body: fd }).then((r) => json<Dataset>(r));
};
export const setPrivacy = (id: string, column: string, share_examples: boolean) =>
  apiFetch(`/api/datasets/${id}/privacy`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ column, share_examples }),
  }).then((r) => json<Dataset>(r));
export const deleteDataset = (id: string) =>
  apiFetch(`/api/datasets/${id}`, { method: "DELETE" }).then((r) => json<Record<string, number>>(r));
export const startAsk = (id: string, question: string) =>
  apiFetch(`/api/datasets/${id}/ask`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }),
  }).then((r) => json<{ run_id: string }>(r));

export const chooseReading = (runId: string, index: number) =>
  apiFetch(`/api/runs/${runId}/choose`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ index }),
  }).then((r) => json<{ run_id: string }>(r));

/** Subscribe to a run. Fetch-based so it can send the bearer token; resumes from Last-Event-ID if the connection drops. */
export function streamRun(runId: string, onEvent: (e: RunEvent) => void): () => void {
  const ctrl = new AbortController();
  const terminal = new Set(["answer", "why", "clarify", "refract", "error"]);
  void streamSSE(`/api/runs/${runId}/events`, {
    signal: ctrl.signal, headers: authHeaders,
    onMessage: (m) => {
      if (!["step", "answer", "why", "clarify", "refract", "error"].includes(m.event)) return;
      onEvent({ type: m.event, data: JSON.parse(m.data) } as RunEvent);
      return terminal.has(m.event);
    },
    onError: (message) => onEvent({ type: "error", data: { message: friendlyMessage(message) } }),
  });
  return () => ctrl.abort();
}

const post = (url: string, body?: unknown) =>
  apiFetch(url, body === undefined ? { method: "POST" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });

export const planCleaning = (id: string) => post(`/api/datasets/${id}/clean/plan`).then((r) => json<CleaningPlan>(r));
export const applyCleaning = (id: string, baseVersion: number, ops: CleanOp[]) =>
  post(`/api/datasets/${id}/clean/apply`, { base_version: baseVersion, ops }).then((r) => json<Dataset>(r));
export const undoDataset = (id: string) => post(`/api/datasets/${id}/undo`).then((r) => json<Dataset>(r));
export const redoDataset = (id: string) => post(`/api/datasets/${id}/redo`).then((r) => json<Dataset>(r));
export const getRecipe = (id: string) => apiFetch(`/api/datasets/${id}/recipe`).then((r) => json<Recipe>(r));

export type RefreshResult = { ok: true; dataset: Dataset; report: RefreshReport } | { ok: false; report: RefreshReport };
/** A broken data contract is an expected outcome (409 + report), not an exception. */
export async function refreshDataset(id: string, file: File): Promise<RefreshResult> {
  const fd = new FormData();
  fd.append("file", file);
  const r = await apiFetch(`/api/datasets/${id}/refresh`, { method: "POST", body: fd });
  if (r.status === 409) {
    const b = await r.json();
    if (b.detail && typeof b.detail === "object") return { ok: false, report: b.detail as RefreshReport };
  }
  const b = await json<{ dataset: Dataset; report: RefreshReport }>(r);
  return { ok: true, ...b };
}

// ------------------------------ dashboards (P4) ------------------------------
import type { ChartSpec as SpecChart, DashboardSpec, SpecPatch } from "./spec";

export interface Dashboard {
  id: string; dataset_id: string; title: string; version: number; spec: DashboardSpec;
  seen_dataset_version: number; can_undo: boolean; can_redo: boolean; description: string;
  created_at: string; updated_at: string;
}
export interface DashboardSummary { id: string; dataset_id: string; title: string; tiles: number; updated_at: string }
export interface TileResult {
  id: string; layout: { x: number; y: number; w: number; h: number }; question?: string | null;
  chart: SpecChart; columns?: string[]; rows?: unknown[][]; truncated?: boolean; sql?: string;
  verification?: { status: "verified" | "caveat" | "unverified"; reason: string };
  notes?: string[]; explanation?: string[]; error: string | null;
}
export interface DashboardResults { dashboard_version?: number; dataset_version: number; tiles: TileResult[] }
export interface CrossFilter { source_tile: string; field: string; values: (string | number | boolean)[] }
export type FilterValues = Record<string, unknown>;
export type FieldValues =
  | { kind: "temporal"; min: string | null; max: string | null }
  | { kind: "categorical" | "boolean"; values: string[]; truncated: boolean };
export interface EditPlan { kind: "patch" | "ask" | "unknown"; ops: SpecPatch[]; description: string; question: string | null; source: string }
export interface TileDiff { tile_id: string; title: string; kind: "value" | "total" | "rows"; before: number | null; after: number | null; rows_before: number; rows_after: number }
export interface Changes {
  changed: boolean; from_version: number; to_version: number; reverted: boolean; tiles: TileDiff[];
  entries: { version: number; kind: string; description: string; report?: RefreshReport | null }[];
}
export interface ShareInfo { id: string; dashboard_id: string; created_at: string; expires_at: string; revoked: boolean; dashboard_version: number; dataset_version: number }
export interface SharedDashboard {
  title: string; spec: DashboardSpec; dataset_name: string; data_version: number; expires_at: string; read_only: true;
  dimensions: { name: string; kind: string }[];
}

const jpost = (url: string, body?: unknown) => post(url, body ?? {});
export const listDashboards = (datasetId: string) =>
  apiFetch(`/api/dashboards?dataset_id=${encodeURIComponent(datasetId)}`).then((r) => json<DashboardSummary[]>(r));
export const createDashboard = (datasetId: string, title: string) =>
  jpost("/api/dashboards", { dataset_id: datasetId, title }).then((r) => json<Dashboard>(r));
export const getDashboard = (id: string) => apiFetch(`/api/dashboards/${id}`).then((r) => json<Dashboard>(r));
export const deleteDashboard = (id: string) => apiFetch(`/api/dashboards/${id}`, { method: "DELETE" }).then((r) => json<void>(r));
export const patchDashboard = (id: string, baseVersion: number, ops: SpecPatch[], description: string) =>
  jpost(`/api/dashboards/${id}/patch`, { base_version: baseVersion, ops, description }).then((r) => json<Dashboard>(r));
export const undoDashboard = (id: string) => jpost(`/api/dashboards/${id}/undo`).then((r) => json<Dashboard>(r));
export const redoDashboard = (id: string) => jpost(`/api/dashboards/${id}/redo`).then((r) => json<Dashboard>(r));
export const queryDashboard = (id: string, filters: FilterValues, cross: CrossFilter[]) =>
  jpost(`/api/dashboards/${id}/query`, { filters, cross }).then((r) => json<DashboardResults>(r));
export const fieldValues = (id: string, field: string) =>
  apiFetch(`/api/dashboards/${id}/values/${encodeURIComponent(field)}`).then((r) => json<FieldValues>(r));
export const editDashboard = (id: string, instruction: string, baseVersion: number) =>
  jpost(`/api/dashboards/${id}/edit`, { instruction, base_version: baseVersion })
    .then((r) => json<{ plan: EditPlan; dashboard: Dashboard | null }>(r));
export const getChanges = (id: string) => apiFetch(`/api/dashboards/${id}/changes`).then((r) => json<Changes>(r));
export const markChangesSeen = (id: string) => jpost(`/api/dashboards/${id}/changes/seen`).then((r) => json<Dashboard>(r));
export const createShare = (id: string, days: number) =>
  jpost(`/api/dashboards/${id}/share`, { days }).then((r) => json<{ share: ShareInfo; token: string; path: string }>(r));
export const listShares = (id: string) => apiFetch(`/api/dashboards/${id}/shares`).then((r) => json<ShareInfo[]>(r));
export const revokeShare = (id: string) => apiFetch(`/api/shares/${id}`, { method: "DELETE" }).then((r) => json<void>(r));

// public, unauthenticated snapshot access (never sends credentials)
export const openShare = (token: string) => window.fetch(`/api/share/${token}`).then((r) => json<SharedDashboard>(r));
export const queryShare = (token: string, filters: FilterValues, cross: CrossFilter[]) =>
  window.fetch(`/api/share/${token}/query`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filters, cross }),
  }).then((r) => json<DashboardResults>(r));
export const shareFieldValues = (token: string, field: string) =>
  window.fetch(`/api/share/${token}/values/${encodeURIComponent(field)}`).then((r) => json<FieldValues>(r));

// ------------------------------ why, suggestions, feedback (P5) ------------------------------
export const startWhy = (dsId: string, body: { question?: string; ir?: QueryIR; point?: string }) =>
  jpost(`/api/datasets/${dsId}/why`, body).then((r) => json<{ run_id: string }>(r));
export const startTileWhy = (dashId: string, tileId: string, filters: FilterValues, cross: CrossFilter[]) =>
  jpost(`/api/dashboards/${dashId}/tiles/${encodeURIComponent(tileId)}/why`, { filters, cross }).then((r) => json<{ run_id: string }>(r));
export const getSuggestions = (dsId: string) => apiFetch(`/api/datasets/${dsId}/suggestions`).then((r) => json<Suggestion[]>(r));

export type FeedbackReason = "wrong_number" | "misunderstood" | "wrong_chart" | "missing_data" | "slow" | "other";
export interface Expected { kind: "sql" | "ambiguous" | "unanswerable"; sql?: string | null; readings?: string[]; category?: string | null }
export interface Feedback {
  id: string; dataset_id: string; dataset_name: string; run_id: string; dataset_version: number; kind: "answer" | "why";
  verdict: "up" | "down"; question: string; reasons: FeedbackReason[]; comment: string; snapshot: Record<string, unknown>;
  triage: "new" | "accepted" | "rejected"; expected: Expected | null; created_at: string; updated_at: string;
}
export const getFeedback = (runId: string) => apiFetch(`/api/runs/${runId}/feedback`).then((r) => json<Feedback | null>(r));
export const putFeedback = (runId: string, body: { verdict: "up" | "down"; reasons?: FeedbackReason[]; comment?: string }) =>
  apiFetch(`/api/runs/${runId}/feedback`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }).then((r) => json<Feedback>(r));
export const listFeedback = (datasetId: string) => apiFetch(`/api/feedback?dataset_id=${encodeURIComponent(datasetId)}`).then((r) => json<Feedback[]>(r));
export const triageFeedback = (id: string, body: { triage?: Feedback["triage"]; expected?: Expected }) =>
  apiFetch(`/api/feedback/${id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }).then((r) => json<Feedback>(r));
export const exportFeedback = (datasetId?: string) =>
  apiFetch(`/api/feedback/export${datasetId ? `?dataset_id=${encodeURIComponent(datasetId)}` : ""}`).then((r) => json<Record<string, unknown>[]>(r));
