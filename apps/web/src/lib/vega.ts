import type { Answer } from "./api";

function css(name: string, fallback: string): string {
  try { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback; }
  catch { return fallback; }
}

export const pretty = (c: string): string => { const s = c.replace(/_/g, " ").trim(); return s.charAt(0).toUpperCase() + s.slice(1); };

/** Value-axis labels: 12,500 -> 12.5k, 3,200,000 -> 3.2M (Vega expression; plain numbers below 1,000). */
const COMPACT = 'abs(datum.value) >= 1e9 ? format(datum.value / 1e9, ".3~f") + "B" : abs(datum.value) >= 1e6 ? format(datum.value / 1e6, ".3~f") + "M"'
  + ' : abs(datum.value) >= 1e3 ? format(datum.value / 1e3, ".3~f") + "k" : format(datum.value, ".3~f")';

/** The date format that fits the data: monthly points read "Nov 2025", yearly "2025", anything finer "Nov 12, 2025". */
export function timeFormat(values: unknown[]): string {
  const days = values.map((v) => /^\d{4}-(\d{2})-(\d{2})/.exec(String(v))).filter(Boolean) as RegExpExecArray[];
  if (days.length === 0) return "%b %d, %Y";
  if (days.every((m) => m[1] === "01" && m[2] === "01")) return "%Y";
  if (days.every((m) => m[2] === "01")) return "%b %Y";
  return "%b %d, %Y";
}

/** Compile an answer's chart spec + rows to Vega-Lite, themed from CSS variables. */
export function toVegaLite(a: Pick<Answer, "chart" | "columns" | "rows">, height = 260, fit = false): Record<string, unknown> | null {
  const { chart, columns, rows } = a;
  if (!["bar", "line", "area"].includes(chart.mark) || !chart.x || !chart.y) return null;
  const values = rows.map((r) => Object.fromEntries(columns.map((c, i) => [c, r[i]])));
  const text = css("--text", "#16191b"), muted = css("--text-muted", "#5b646b");
  const border = css("--border", "#d9dde0"), accent = css("--accent", "#09794f"), danger = css("--danger", "#c2410c");
  const isTime = /date|time|month|year|day/.test(chart.x);
  const xType = isTime ? "temporal" : "nominal";
  const tfmt = isTime ? timeFormat(rows.map((r) => r[columns.indexOf(chart.x!)])) : "";
  const numeric = (c: string) => rows.some((r) => typeof r[columns.indexOf(c)] === "number");
  const mark = chart.mark === "bar" ? { type: "bar", cornerRadiusEnd: 3, ...(chart.color ? {} : { color: accent }) }
    : chart.mark === "area" ? { type: "area", line: { color: accent }, opacity: 0.25, color: accent }
    : { type: "line", point: true, color: accent, strokeWidth: 2 };
  return {
    $schema: "https://vega.github.io/schema/vega-lite/v5.json",
    data: { values },
    width: "container", height, background: "transparent",
    // fit: `height` is the whole chart including axes, so it can never spill out of a dashboard tile
    ...(fit ? { autosize: { type: "fit", contains: "padding" }, padding: { left: 4, right: 8, top: 6, bottom: 2 } } : {}),
    mark,
    encoding: {
      x: { field: chart.x, type: xType, title: null,
        ...(xType === "nominal" ? { sort: null, axis: { labelAngle: 0, labelLimit: 96, labelOverlap: "parity" } } : { axis: { format: tfmt, labelOverlap: "greedy" } }) },
      y: { field: chart.y, type: "quantitative", title: pretty(chart.y), axis: { labelExpr: COMPACT, titleColor: muted, titleFontSize: 11, titleFontWeight: "normal" } },
      ...(chart.color === "direction"  // a "Why?" contribution chart: drops red, rises green, no legend needed
        ? { color: { field: "direction", type: "nominal", legend: null, scale: { domain: ["down", "up"], range: [danger, accent] } } }
        : chart.color ? { color: { field: chart.color, type: "nominal" } } : {}),
      tooltip: columns.map((c) => ({
        field: c, title: pretty(c),
        ...(c === chart.x && isTime ? { type: "temporal", format: tfmt } : numeric(c) ? { type: "quantitative", format: ",.2~f" } : {}),
      })),
    },
    config: {
      view: { stroke: null },
      axis: { labelColor: muted, domainColor: border, gridColor: border, tickColor: border, labelFontSize: 11 },
      legend: { labelColor: text, titleColor: text },
      range: { category: [accent, "#3b82f6", "#f59e0b", "#ec4899", "#8b5cf6", "#14b8a6"] },
    },
  };
}

export function fmt(v: unknown): string {
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (v == null) return "—";
  return String(v).replace(/ 00:00:00$/, "");
}
