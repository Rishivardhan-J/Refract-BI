import { describe, expect, it } from "vitest";
import { DashboardSpecSchema } from "./lib/spec";

describe("spec schema", () => {
  it("accepts a valid dashboard", () => {
    const r = DashboardSpecSchema.safeParse({
      title: "Sales",
      tiles: [{ id: "t1", query: { metrics: ["revenue"] }, chart: { mark: "bar", x: "region", y: "revenue" } }],
    });
    expect(r.success).toBe(true);
  });
  it("rejects raw SQL in a tile", () => {
    const r = DashboardSpecSchema.safeParse({
      title: "x",
      tiles: [{ id: "t1", query: "SELECT 1", chart: { mark: "bar" } }],
    });
    expect(r.success).toBe(false);
  });
});
