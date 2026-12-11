export interface ColumnProfile {
  name: string; dtype: string; kind: string; null_count: number; distinct_count: number;
  min: unknown; max: unknown; mean: number | null; top_values: unknown[]; looks_like_id: boolean;
  suggestion: string | null;
}
export interface Metric { name: string; label: string; agg: string; column: string | null }
export interface Dimension { name: string; label: string; kind: string; sample_values: string[] }
export interface Dataset {
  id: string; name: string; table: string;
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
  verification: Verification; custom_sql?: boolean; repairs?: number;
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
