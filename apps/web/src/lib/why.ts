import type { WhyResult, WhySegment } from "./api";

/** Format a number the way the narration does (thousands separators, at most 2 decimals). */
export function num(x: number): string {
  const a = Math.abs(x);
  const o: Intl.NumberFormatOptions = a >= 1000 ? { maximumFractionDigits: 0 } : { maximumFractionDigits: 2 };
  return x.toLocaleString(undefined, o);
}
export const signed = (x: number) => (x > 0 ? "+" : x < 0 ? "−" : "") + num(Math.abs(x));
export const pct = (x: number | null | undefined, sign = false) =>
  x == null ? "—" : `${sign ? (x > 0 ? "+" : x < 0 ? "−" : "") : ""}${Math.abs(x * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;

/** Rows for the contribution chart: the strongest dimension's segments by change, biggest movers first. */
export function contributionRows(r: WhyResult, dimension?: string): { columns: string[]; rows: [string, number, string][]; label: string } {
  const t = r.tables.find((x) => x.dimension === (dimension ?? r.drivers[0]?.dimension)) ?? r.tables[0];
  if (!t) return { columns: ["segment", "change", "direction"], rows: [], label: "" };
  const rows = [...t.segments].sort((a: WhySegment, b: WhySegment) => a.delta - b.delta)
    .map((s) => [s.value, s.delta, s.delta < 0 ? "down" : "up"] as [string, number, string]);
  return { columns: ["segment", "change", "direction"], rows, label: t.label };
}

export function headline(r: WhyResult): string {
  const arrow = r.direction === "flat" ? "didn't change" : r.direction === "up" ? "rose" : "fell";
  return `${r.metric_label} ${arrow}${r.pct != null && r.direction !== "flat" ? ` ${pct(Math.abs(r.pct))}` : ""}: ${r.previous.label} → ${r.current.label}`;
}
