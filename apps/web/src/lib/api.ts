export interface ColumnProfile {
  name: string; dtype: string; kind: string; null_count: number; distinct_count: number;
  min: unknown; max: unknown; mean: number | null; top_values: unknown[]; looks_like_id: boolean;
  suggestion: string | null;
}
export interface Metric { name: string; label: string; agg: string; column: string | null }
export interface Dimension { name: string; label: string; kind: string; sample_values: string[] }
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
}
export interface DatasetSummary { id: string; name: string; rows: number; columns: number }
export interface ChartSpec { mark: string; x?: string; y?: string; color?: string; title?: string }
export interface Check { name: string; status: "pass" | "warn" | "fail" | "skip"; detail: string }
export interface Verification { status: "verified" | "caveat" | "unverified"; reason: string; checks?: Check[] }
export interface Answer {
  question: string; title: string; chart: ChartSpec; sql: string; explanation: string[];
  assumptions: string[]; confidence: number; source: string; columns: string[]; rows: unknown[][];
  truncated: boolean; timings: Record<string, number>;
  verification: Verification; custom_sql?: boolean; repairs?: number; dataset_version?: number;
}
export interface RefractOption {
  label: string; chart: ChartSpec; columns: string[]; rows: unknown[][]; explanation: string[]; assumptions: string[];
}
export interface Refraction { question: string; term: string | null; options: RefractOption[] }
export interface StepEvent { name: string; status: string; label: string }
export type RunEvent =
  | { type: "step"; data: StepEvent }
  | { type: "answer"; data: Answer }
  | { type: "clarify"; data: { message: string } }
  | { type: "refract"; data: Refraction }
  | { type: "error"; data: { message: string } };

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = `${r.status}`;
    try { const b = await r.json(); msg = typeof b.detail === "string" ? b.detail : msg; } catch { /* keep status */ }
    throw new Error(msg);
  }
  return r.json();
}

export const getHealth = () => fetch("/api/health").then((r) => json<{ status: string; version: string; llm: boolean }>(r));
export const listDatasets = () => fetch("/api/datasets").then((r) => json<DatasetSummary[]>(r));
export const getDataset = (id: string) => fetch(`/api/datasets/${id}`).then((r) => json<Dataset>(r));
export const loadSample = (name: string) => fetch(`/api/datasets/sample/${name}`, { method: "POST" }).then((r) => json<Dataset>(r));
export const uploadDataset = (file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return fetch("/api/datasets", { method: "POST", body: fd }).then((r) => json<Dataset>(r));
};
export const startAsk = (id: string, question: string) =>
  fetch(`/api/datasets/${id}/ask`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }),
  }).then((r) => json<{ run_id: string }>(r));

export const chooseReading = (runId: string, index: number) =>
  fetch(`/api/runs/${runId}/choose`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ index }),
  }).then((r) => json<{ run_id: string }>(r));

/** Subscribe to a run. EventSource auto-reconnects with Last-Event-ID, so streams resume. */
export function streamRun(runId: string, onEvent: (e: RunEvent) => void): () => void {
  const es = new EventSource(`/api/runs/${runId}/events`);
  const terminal = new Set(["answer", "clarify", "refract", "error"]);
  for (const type of ["step", "answer", "clarify", "refract", "error"] as const) {
    es.addEventListener(type, (m) => {
      onEvent({ type, data: JSON.parse((m as MessageEvent).data) } as RunEvent);
      if (terminal.has(type)) es.close();
    });
  }
  return () => es.close();
}

const post = (url: string, body?: unknown) =>
  fetch(url, body === undefined ? { method: "POST" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });

export const planCleaning = (id: string) => post(`/api/datasets/${id}/clean/plan`).then((r) => json<CleaningPlan>(r));
export const applyCleaning = (id: string, baseVersion: number, ops: CleanOp[]) =>
  post(`/api/datasets/${id}/clean/apply`, { base_version: baseVersion, ops }).then((r) => json<Dataset>(r));
export const undoDataset = (id: string) => post(`/api/datasets/${id}/undo`).then((r) => json<Dataset>(r));
export const redoDataset = (id: string) => post(`/api/datasets/${id}/redo`).then((r) => json<Dataset>(r));
export const getRecipe = (id: string) => fetch(`/api/datasets/${id}/recipe`).then((r) => json<Recipe>(r));

export type RefreshResult = { ok: true; dataset: Dataset; report: RefreshReport } | { ok: false; report: RefreshReport };
/** A broken data contract is an expected outcome (409 + report), not an exception. */
export async function refreshDataset(id: string, file: File): Promise<RefreshResult> {
  const fd = new FormData();
  fd.append("file", file);
  const r = await fetch(`/api/datasets/${id}/refresh`, { method: "POST", body: fd });
  if (r.status === 409) {
    const b = await r.json();
    if (b.detail && typeof b.detail === "object") return { ok: false, report: b.detail as RefreshReport };
  }
  const b = await json<{ dataset: Dataset; report: RefreshReport }>(r);
  return { ok: true, ...b };
}
