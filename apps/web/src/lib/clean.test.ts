import { describe, expect, it } from "vitest";
import type { CleaningPlan, Dataset, PlanItem } from "./api";
import { approvedOps, canRedo, canUndo, fileSafeName, likelyIssues, safeIds, sampleLine, showCell } from "./clean";

const item = (id: string, safe: boolean, op = "trim"): PlanItem => ({
  id, safe, op: { op, column: id }, description: id, rationale: "", kind: "whitespace",
  preview: { op: { op }, description: id, affected_rows: 1, new_nulls: 0, rows_before: 1, rows_after: 1, columns_after: [], samples: [] },
});
const plan: CleaningPlan = { base_version: 0, source: "rules", items: [item("a", true), item("b", false), item("c", true)], findings: [], notes: [] };

describe("clean helpers", () => {
  it("selects only safe items for 'approve all safe'", () => {
    expect(safeIds(plan)).toEqual(["a", "c"]);
  });
  it("keeps plan order regardless of approval order", () => {
    expect(approvedOps(plan, new Set(["c", "a"])).map((o) => o.column)).toEqual(["a", "c"]);
    expect(approvedOps(plan, new Set())).toEqual([]);
  });
  it("makes invisible whitespace visible in samples", () => {
    expect(showCell("  north ")).toBe("··north·");
    expect(showCell(null)).toBe("(empty)");
    expect(showCell("")).toBe("(blank)");
    expect(sampleLine({ column: "c", before: " x", after: "x", count: 1200 })).toContain("×1,200");
  });
  it("derives undo/redo from the head position", () => {
    const base = { version: 1, history: [{}, {}, {}] } as unknown as Dataset;
    expect(canUndo(base) && canRedo(base)).toBe(true);
    expect(canUndo({ ...base, version: 0 })).toBe(false);
    expect(canRedo({ ...base, version: 2 })).toBe(false);
  });
  it("counts likely issues from the profile", () => {
    const ds = { profile: { duplicate_rows: 3, columns: [{ suggestion: "date_text" }, { suggestion: null }] } } as unknown as Dataset;
    expect(likelyIssues(ds)).toBe(2);
  });
  it("makes safe download names", () => {
    expect(fileSafeName("Q3 Sales (final).csv")).toBe("q3_sales_final_csv");
  });
});
