import type { CleaningPlan, Dataset, PlanItem, Sample } from "./api";

export const KIND_LABEL: Record<string, string> = {
  whitespace: "Spacing", category_variants: "Spellings", date_text: "Dates", numeric_text: "Numbers",
  nulls: "Missing values", duplicates: "Duplicates", model: "Suggested",
};

export const safeIds = (plan: CleaningPlan): string[] => plan.items.filter((i) => i.safe).map((i) => i.id);

/** The ops the user approved, in plan order (order matters: trim before map_values, dedupe last). */
export const approvedOps = (plan: CleaningPlan, approved: ReadonlySet<string>) =>
  plan.items.filter((i) => approved.has(i.id)).map((i) => i.op);

export const canUndo = (ds: Dataset) => ds.version > 0;
export const canRedo = (ds: Dataset) => ds.version + 1 < ds.history.length;

/** A cheap hint for the tab badge, before any plan has been requested. */
export function likelyIssues(ds: Dataset): number {
  const p = ds.profile;
  return p.columns.filter((c) => c.suggestion).length + (p.duplicate_rows > 0 ? 1 : 0);
}

export function showCell(v: unknown): string {
  if (v === null || v === undefined) return "(empty)";
  if (typeof v === "string") return v === "" ? "(blank)" : JSON.stringify(v).slice(1, -1).replace(/^ +| +$/g, (m) => "·".repeat(m.length));
  return String(v);
}

/** Group samples so one column's before→after pairs read as a list. */
export const sampleLine = (s: Sample) =>
  `${showCell(s.before)} → ${showCell(s.after)}${s.count > 1 ? `  ×${s.count.toLocaleString()}` : ""}`;

export function itemTone(i: PlanItem): "safe" | "review" {
  return i.safe ? "safe" : "review";
}

export function fileSafeName(s: string): string {
  return s.replace(/[^a-z0-9]+/gi, "_").replace(/^_|_$/g, "").toLowerCase() || "dataset";
}
