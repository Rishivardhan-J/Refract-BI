/** Pure dashboard logic: filter state, cross-filter, patches, layout diffing, export. No React, no network. */
import type { Answer, CrossFilter, FilterValues } from "./api";
import type { DashboardSpec, FilterSpec, QueryIR, SpecPatch, TileSpec } from "./spec";

export type Kinds = Record<string, string>; // dimension name -> "categorical" | "temporal" | "boolean"

export const MARKS = ["bar", "line", "area", "table", "kpi"] as const;
export const MARK_LABEL: Record<string, string> = { bar: "Bar", line: "Line", area: "Area", table: "Table", kpi: "Number" };
export const GRAINS = ["day", "week", "month", "quarter", "year"] as const;

/** Control values start from each filter's saved default. */
export function initialValues(spec: DashboardSpec): FilterValues {
  const v: FilterValues = {};
  for (const f of spec.filters) if (f.default != null) v[f.id] = f.default;
  return v;
}

/** Keep what the user has set for filters that still exist; filters that are new start from their saved default. */
export function syncValues(spec: DashboardSpec, cur: FilterValues): FilterValues {
  const out: FilterValues = {};
  for (const f of spec.filters) {
    if (f.id in cur) out[f.id] = cur[f.id];
    else if (f.default != null) out[f.id] = f.default;
  }
  return out;
}

/** Identity of everything that changes what the tiles *show* (not where they sit), so moving a tile doesn't re-query. */
export function contentKey(spec: DashboardSpec): string {
  return JSON.stringify([spec.tiles.map((t) => [t.id, t.query, t.chart]), spec.filters.map((f) => [f.id, f.field, f.type])]);
}

export function isEmptyValue(v: unknown): boolean {
  return v == null || v === "" || (Array.isArray(v) && v.every((x) => x == null || x === ""));
}

export const sameValue = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** Values that differ from what is saved, for the "Save as default" affordance. */
export function dirtyFilters(spec: DashboardSpec, values: FilterValues): FilterSpec[] {
  return spec.filters.filter((f) => !sameValue(isEmptyValue(values[f.id]) ? null : values[f.id], f.default ?? null));
}

/** Request body for the query endpoint. Cleared filters are sent as explicit null so a saved default does not return. */
export function activeValues(spec: DashboardSpec, values: FilterValues): FilterValues {
  const out: FilterValues = {};
  for (const f of spec.filters) out[f.id] = isEmptyValue(values[f.id]) ? null : values[f.id];
  return out;
}

/** One cross-filter at a time: clicking a new mark replaces it, clicking the same mark clears it. */
export function toggleCross(cur: CrossFilter | null, tile: string, field: string, value: string | number | boolean): CrossFilter | null {
  if (cur && cur.source_tile === tile && cur.field === field && cur.values.length === 1 && cur.values[0] === value) return null;
  return { source_tile: tile, field, values: [value] };
}

/** Cross-filter only on grouping fields that are not dates (a bar is a category; a line point is a moment). */
export function crossField(tile: TileSpec, kinds: Kinds): string | null {
  const x = tile.chart.x;
  if (!x || !["bar", "area", "line"].includes(tile.chart.mark)) return null;
  if (!tile.query.dimensions.includes(x)) return null;
  const k = kinds[x];
  return k && k !== "temporal" ? x : null;
}

let counter = 0;
export function newTileId(): string {
  counter += 1;
  return `t${Date.now().toString(36)}${counter.toString(36)}`;
}

/** The tile for a pinned answer, or null when it cannot be one (custom SQL has no IR). */
export function tileFromAnswer(a: Answer): TileSpec | null {
  if (a.custom_sql || !a.ir) return null;
  const { mark, x, y, color, title } = a.chart;
  return {
    id: newTileId(),
    query: a.ir as QueryIR,
    chart: { mark: mark as TileSpec["chart"]["mark"], ...(x ? { x } : {}), ...(y ? { y } : {}), ...(color ? { color } : {}),
      title: (a.title || title || "").slice(0, 120) || undefined },
    layout: { x: 0, y: 0, w: 6, h: 4 },
    question: a.question?.slice(0, 500),
  };
}

export const pinOp = (t: TileSpec): SpecPatch => ({ op: "add_tile", tile: t, auto_place: true });

export interface GridItem { i: string; x: number; y: number; w: number; h: number }

/** A set_layouts patch if the grid differs from the spec, else null (so resizing nothing writes nothing). */
export function layoutPatch(spec: DashboardSpec, grid: readonly GridItem[]): SpecPatch | null {
  const byId = new Map(spec.tiles.map((t) => [t.id, t.layout]));
  const changed = grid.filter((g) => {
    const l = byId.get(g.i);
    return l && (l.x !== g.x || l.y !== g.y || l.w !== g.w || l.h !== g.h);
  });
  if (!changed.length) return null;
  return { op: "set_layouts", layouts: grid.filter((g) => byId.has(g.i)).map((g) => ({ id: g.i, layout: { x: g.x, y: g.y, w: g.w, h: g.h } })) };
}

export interface InspectorDraft { title: string; mark: string; metrics: string[]; dimensions: string[]; time_grain: string | null }

export function draftOf(t: TileSpec): InspectorDraft {
  return { title: t.chart.title ?? "", mark: t.chart.mark, metrics: [...t.query.metrics], dimensions: [...t.query.dimensions],
    time_grain: t.query.time_grain ?? null };
}

/** Patch ops for an inspector edit. Query changes first (they re-derive the chart), then an explicit mark change. */
export function inspectorOps(t: TileSpec, d: InspectorDraft, kinds: Kinds): SpecPatch[] {
  const ops: SpecPatch[] = [];
  const dated = d.dimensions.some((n) => kinds[n] === "temporal");
  const grain = dated ? (d.time_grain ?? "month") : null;
  const changedQuery = JSON.stringify([t.query.metrics, t.query.dimensions, t.query.time_grain ?? null]) !==
    JSON.stringify([d.metrics, d.dimensions, grain]);
  if (changedQuery) {
    const query = { ...t.query, metrics: d.metrics, dimensions: d.dimensions, time_grain: grain as QueryIR["time_grain"],
      sort: t.query.sort.filter((s) => d.metrics.includes(s.by) || d.dimensions.includes(s.by)) };
    ops.push({ op: "set_query", id: t.id, query });
  }
  if (d.mark !== t.chart.mark) ops.push({ op: "set_mark", id: t.id, mark: d.mark as "bar" });
  if (d.title.trim() && d.title.trim() !== (t.chart.title ?? "")) ops.push({ op: "set_title", id: t.id, title: d.title.trim().slice(0, 120) });
  return ops;
}

export function describeOps(ops: SpecPatch[]): string {
  if (ops.length === 1 && ops[0].op === "add_tile") return `Pinned “${ops[0].tile.chart.title ?? "chart"}”`;
  return ops.map((o) => ({ add_tile: "Added a chart", remove_tile: "Removed a chart", set_mark: "Changed chart type",
    set_title: "Renamed", set_query: "Edited a chart", set_layouts: "Moved charts", add_filter: "Added a filter",
    remove_filter: "Removed a filter", set_filter_default: "Saved filter default" }[o.op])).filter((v, i, a) => a.indexOf(v) === i).join(", ");
}

// ------------------------------ export ------------------------------
/** RFC 4180 CSV. Cells that start with = + - @ are prefixed with ' so a spreadsheet won't run them as formulas. */
export function csvOf(columns: string[], rows: unknown[][]): string {
  const cell = (v: unknown): string => {
    if (v == null) return "";
    let s = String(v);
    if (/^[=+\-@\t\r]/.test(s) && !(typeof v === "number")) s = `'${s}`;
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map(cell).join(","), ...rows.map((r) => r.map(cell).join(","))].join("\r\n") + "\r\n";
}

export const fileSafe = (s: string) => s.replace(/[^\w.-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "tile";

export function download(name: string, href: string): void {
  const a = document.createElement("a");
  a.href = href; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}

export function downloadText(name: string, text: string, type = "text/csv;charset=utf-8"): void {
  const url = URL.createObjectURL(new Blob(["﻿" + text], { type }));
  download(name, url);
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

