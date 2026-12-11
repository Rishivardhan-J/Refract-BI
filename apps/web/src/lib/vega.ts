import type { Answer } from "./api";

function css(name: string, fallback: string): string {
  try { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback; }
  catch { return fallback; }
}

/** Compile an answer's chart spec + rows to Vega-Lite, themed from CSS variables. */
export function toVegaLite(a: Pick<Answer, "chart" | "columns" | "rows">, height = 260, fit = false): Record<string, unknown> | null {
  const { chart, columns, rows } = a;
  if (!["bar", "line", "area"].includes(chart.mark) || !chart.x || !chart.y) return null;
  const values = rows.map((r) => Object.fromEntries(columns.map((c, i) => [c, r[i]])));
  const text = css("--text", "#16191b"), muted = css("--text-muted", "#5b646b");
  const border = css("--border", "#d9dde0"), accent = css("--accent", "#0b8a63"), danger = css("--danger", "#c2410c");
  const isTime = /date|time|month|year|day/.test(chart.x);
  const xType = isTime ? "temporal" : "nominal";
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
        ...(xType === "nominal" ? { sort: null, axis: { labelAngle: 0, labelLimit: 96, labelOverlap: "parity" } } : {}) },
      y: { field: chart.y, type: "quantitative", title: null },
      ...(chart.color === "direction"  // a "Why?" contribution chart: drops red, rises green, no legend needed
        ? { color: { field: "direction", type: "nominal", legend: null, scale: { domain: ["down", "up"], range: [danger, accent] } } }
        : chart.color ? { color: { field: chart.color, type: "nominal" } } : {}),
      tooltip: columns.map((c) => ({ field: c })),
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
