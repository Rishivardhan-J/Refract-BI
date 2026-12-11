import { describe, expect, it } from "vitest";
import type { Answer } from "./api";
import {
  activeValues, contentKey, crossField, csvOf, dirtyFilters, draftOf, initialValues, inspectorOps, layoutPatch, syncValues, tileFromAnswer, toggleCross,
} from "./dash";
import { DashboardSpecSchema, SpecPatchSchema, type DashboardSpec, type TileSpec } from "./spec";

const tile = (over: Partial<TileSpec> = {}): TileSpec => ({
  id: "t1", query: { metrics: ["total_amount"], dimensions: ["region"], filters: [], sort: [], limit: 1000 },
  chart: { mark: "bar", x: "region", y: "total_amount", title: "Amount by region" }, layout: { x: 0, y: 0, w: 6, h: 4 }, ...over,
});
const spec = (over: Partial<DashboardSpec> = {}): DashboardSpec =>
  ({ version: "0", title: "D", filters: [], tiles: [tile()], ...over });
const kinds = { region: "categorical", order_date: "temporal", product: "categorical" };

describe("filters and cross-filter", () => {
  const s = spec({ filters: [
    { id: "r", field: "region", type: "multiselect", default: ["West"] },
    { id: "d", field: "order_date", type: "daterange" }] });
  it("starts from saved defaults, keeps user values, defaults only new filters", () => {
    expect(initialValues(s)).toEqual({ r: ["West"] });
    expect(syncValues(s, { r: ["East"] })).toEqual({ r: ["East"] });
    const added = spec({ filters: [...s.filters, { id: "p", field: "product", type: "select", default: "Widget" }] });
    expect(syncValues(added, { r: ["East"] })).toEqual({ r: ["East"], p: "Widget" });
    expect(syncValues(spec(), { r: ["East"] })).toEqual({});
  });
  it("sends explicit nulls for cleared filters so a default can't silently come back", () => {
    expect(activeValues(s, { r: [], d: ["2025-01-01", null] })).toEqual({ r: null, d: ["2025-01-01", null] });
    expect(activeValues(s, {})).toEqual({ r: null, d: null });
  });
  it("flags values that differ from what is saved", () => {
    expect(dirtyFilters(s, { r: ["West"] })).toEqual([]);
    expect(dirtyFilters(s, { r: ["East"] }).map((f) => f.id)).toEqual(["r"]);
    expect(dirtyFilters(s, { r: ["West"], d: ["2025-01-01", "2025-02-01"] }).map((f) => f.id)).toEqual(["d"]);
    expect(dirtyFilters(s, { r: null }).map((f) => f.id)).toEqual(["r"]); // clearing a saved default is a change
  });
  it("toggles one cross-filter: replace on a new mark, clear on the same mark", () => {
    const a = toggleCross(null, "t1", "region", "West");
    expect(a).toEqual({ source_tile: "t1", field: "region", values: ["West"] });
    expect(toggleCross(a, "t1", "region", "East")?.values).toEqual(["East"]);
    expect(toggleCross(a, "t1", "region", "West")).toBeNull();
    expect(toggleCross(a, "t2", "region", "West")?.source_tile).toBe("t2");
  });
  it("only makes category marks clickable, never dates or ungrouped tiles", () => {
    expect(crossField(tile(), kinds)).toBe("region");
    expect(crossField(tile({ query: { ...tile().query, dimensions: ["order_date"] }, chart: { mark: "line", x: "order_date", y: "total_amount" } }), kinds)).toBeNull();
    expect(crossField(tile({ chart: { mark: "kpi", y: "total_amount" } }), kinds)).toBeNull();
    expect(crossField(tile({ chart: { mark: "table" } }), kinds)).toBeNull();
  });
  it("moving a tile does not change what the tiles show", () => {
    const moved = spec({ tiles: [tile({ layout: { x: 6, y: 2, w: 3, h: 5 } })] });
    expect(contentKey(moved)).toBe(contentKey(spec()));
    expect(contentKey(spec({ tiles: [tile({ chart: { mark: "table" } })] }))).not.toBe(contentKey(spec()));
  });
});

describe("pin", () => {
  const answer = {
    question: "revenue by region", title: "Total amount by region", chart: { mark: "bar", x: "region", y: "total_amount" },
    ir: { metrics: ["total_amount"], dimensions: ["region"], filters: [], sort: [], time_grain: null, limit: 1000 },
  } as unknown as Answer;
  it("turns an answer's IR + chart into a valid tile, with a fresh id each time", () => {
    const a = tileFromAnswer(answer)!, b = tileFromAnswer(answer)!;
    expect(a.id).not.toBe(b.id);
    expect(a.query.metrics).toEqual(["total_amount"]);
    expect(a.chart).toMatchObject({ mark: "bar", x: "region", title: "Total amount by region" });
    expect(DashboardSpecSchema.safeParse(spec({ tiles: [a] })).success).toBe(true);
    expect(SpecPatchSchema.safeParse({ op: "add_tile", tile: a }).success).toBe(true);
  });
  it("refuses custom SQL (no IR to refresh)", () => {
    expect(tileFromAnswer({ ...answer, custom_sql: true, ir: null })).toBeNull();
    expect(tileFromAnswer({ ...answer, ir: null })).toBeNull();
  });
});

describe("layout and inspector patches", () => {
  it("writes nothing when the grid matches the spec", () => {
    expect(layoutPatch(spec(), [{ i: "t1", x: 0, y: 0, w: 6, h: 4 }])).toBeNull();
    expect(layoutPatch(spec(), [{ i: "ghost", x: 3, y: 3, w: 2, h: 2 }])).toBeNull();
  });
  it("emits one set_layouts with every tile when something moved", () => {
    const s = spec({ tiles: [tile(), tile({ id: "t2", layout: { x: 6, y: 0, w: 6, h: 4 } })] });
    const p = layoutPatch(s, [{ i: "t1", x: 0, y: 0, w: 6, h: 6 }, { i: "t2", x: 6, y: 0, w: 6, h: 4 }]);
    expect(p).toEqual({ op: "set_layouts", layouts: [
      { id: "t1", layout: { x: 0, y: 0, w: 6, h: 6 } }, { id: "t2", layout: { x: 6, y: 0, w: 6, h: 4 } }] });
    expect(SpecPatchSchema.safeParse(p).success).toBe(true);
  });
  it("inspector: no change -> no ops; query before mark before title", () => {
    const t = tile();
    expect(inspectorOps(t, draftOf(t), kinds)).toEqual([]);
    const ops = inspectorOps(t, { ...draftOf(t), title: "New", mark: "table", metrics: ["avg_amount"] }, kinds);
    expect(ops.map((o) => o.op)).toEqual(["set_query", "set_mark", "set_title"]);
    expect(ops[0]).toMatchObject({ query: { metrics: ["avg_amount"], dimensions: ["region"] } });
    ops.forEach((o) => expect(SpecPatchSchema.safeParse(o).success).toBe(true));
  });
  it("inspector: a date grouping gets a grain, a non-date one clears it", () => {
    const t = tile();
    const dated = inspectorOps(t, { ...draftOf(t), dimensions: ["order_date"] }, kinds)[0];
    expect(dated).toMatchObject({ query: { dimensions: ["order_date"], time_grain: "month" } });
    const dt = tile({ query: { ...t.query, dimensions: ["order_date"], time_grain: "week" } });
    expect(inspectorOps(dt, { ...draftOf(dt), dimensions: ["region"] }, kinds)[0]).toMatchObject({ query: { time_grain: null } });
    expect(inspectorOps(dt, { ...draftOf(dt), time_grain: "year" }, kinds)[0]).toMatchObject({ query: { time_grain: "year" } });
  });
});

describe("csv export", () => {
  it("quotes per RFC 4180", () => {
    expect(csvOf(["a", "b"], [["x,y", 'say "hi"'], [1, null]])).toBe('a,b\r\n"x,y","say ""hi"""\r\n1,\r\n');
  });
  it("defuses spreadsheet formulas in text but leaves real negative numbers alone", () => {
    const out = csvOf(["v"], [["=HYPERLINK(\"http://evil\")"], ["+1"], ["@cmd"], ["-2"], [-2]]);
    expect(out).toContain("\"'=HYPERLINK(\"\"http://evil\"\")\"");
    expect(out).toContain("'+1") ; expect(out).toContain("'@cmd"); expect(out).toContain("'-2");
    expect(out.trim().endsWith("-2")).toBe(true); // the numeric -2
  });
});

describe("spec schemas", () => {
  it("accept the new fields and reject unknown ones", () => {
    const s = { title: "x", filters: [{ id: "f", field: "region", type: "multiselect", default: ["West"] }],
      tiles: [{ ...tile(), question: "q" }] };
    expect(DashboardSpecSchema.safeParse(s).success).toBe(true);
    expect(DashboardSpecSchema.safeParse({ ...s, tiles: [{ ...tile(), sql: "SELECT 1" }] }).success).toBe(false);
  });
  it("patches have no raw-SQL op", () => {
    expect(SpecPatchSchema.safeParse({ op: "run_sql", sql: "DROP" }).success).toBe(false);
    expect(SpecPatchSchema.safeParse({ op: "set_mark", id: "t1", mark: "pie" }).success).toBe(false);
    expect(SpecPatchSchema.safeParse({ op: "set_mark", id: "t1; DROP", mark: "bar" }).success).toBe(false);
  });
});
