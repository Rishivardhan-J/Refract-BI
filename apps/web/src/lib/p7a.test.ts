import { describe, expect, it } from "vitest";
import type { Dataset, RunEvent } from "./api";
import { ApiError, friendly, friendlyMessage } from "./errors";
import { applyEvent, type Turn } from "./store";
import { editIdeas } from "./suggest";
import { pretty, timeFormat, toVegaLite } from "./vega";

describe("friendly errors", () => {
  it("rewords a rate limit with the wait", () => {
    expect(friendly(new ApiError("too many requests; try again in 12s", 429, 12))).toBe("You're going a little fast. Try again in 12 seconds.");
    expect(friendly(new ApiError("too many requests; try again in 1s", 429))).toContain("1 second.");
  });
  it("explains the concurrent-run limit differently", () => {
    expect(friendly(new ApiError("you already have 3 questions running; wait for one to finish", 429, 5))).toContain("few questions running");
  });
  it("explains bad uploads in plain words", () => {
    expect(friendly(new ApiError("file is larger than the 50 MB limit", 400))).toContain("too big");
    expect(friendly(new ApiError("unsupported file type (use .csv, .tsv, .xlsx)", 400))).toContain("CSV, TSV and Excel");
    expect(friendly(new ApiError("file is empty", 400))).toContain("no data rows");
  });
  it("says the server is unreachable for network failures and gateway errors", () => {
    expect(friendly(new TypeError("Failed to fetch"))).toContain("Can't reach");
    expect(friendly(new ApiError("network", 0))).toContain("Can't reach");
    expect(friendly(new ApiError("502", 502))).toContain("Can't reach");
    expect(friendly(new ApiError("boom", 500))).toContain("our side");
  });
  it("keeps a plain sentence from the server (a refused edit) and capitalises it", () => {
    expect(friendly(new ApiError("this chart needs a date", 422))).toBe("This chart needs a date.");
  });
  it("rewords stream errors", () => {
    expect(friendlyMessage("Request failed (429)")).toContain("going a little fast");
    expect(friendlyMessage("Lost connection to the server.")).toContain("Lost the connection");
    expect(friendlyMessage("Query failed: x")).toBe("Query failed: x");
  });
});

describe("clarify choices", () => {
  const t: Turn = { id: "a", runId: "a", question: "q", steps: [], status: "running" };
  it("keeps the measures the server offers", () => {
    const e = { type: "clarify", data: { message: "Which?", metrics: [{ name: "total_amount", label: "Total amount" }] } } as RunEvent;
    expect(applyEvent(t, e)).toMatchObject({ status: "clarify", choices: [{ name: "total_amount", label: "Total amount" }] });
  });
});

describe("chart formatting", () => {
  it("picks the date format that fits the data", () => {
    expect(timeFormat(["2025-01-01", "2025-02-01"])).toBe("%b %Y");
    expect(timeFormat(["2024-01-01 00:00:00", "2025-01-01 00:00:00"])).toBe("%Y");
    expect(timeFormat(["2025-01-03", "2025-01-04"])).toBe("%b %d, %Y");
  });
  it("titles the value axis and formats tooltips", () => {
    const spec = toVegaLite({ chart: { mark: "bar", x: "region", y: "total_amount" } as never, columns: ["region", "total_amount"], rows: [["West", 1234.5]] }) as {
      encoding: { y: { title: string; axis: { labelExpr: string } }; tooltip: { title: string; format?: string }[] } };
    expect(spec.encoding.y.title).toBe("Total amount");
    expect(spec.encoding.y.axis.labelExpr).toContain("1e3");
    expect(spec.encoding.tooltip[1]).toMatchObject({ title: "Total amount", format: ",.2~f" });
    expect(pretty("order_month")).toBe("Order month");
  });
});

describe("dashboard edit ideas", () => {
  const ds = {
    semantic: { time_column: "ship_date", metrics: [{ name: "row_count", label: "Number of rows", agg: "count" }, { name: "total_cost", label: "Total cost", agg: "sum" }],
      dimensions: [{ name: "carrier", label: "Carrier", kind: "categorical", sample_values: [] }] },
    profile: { columns: [{ name: "ship_date", max: "2025-12-30" }] },
  } as unknown as Dataset;
  it("uses this dataset's columns, not amount/region", () => {
    const { ideas, add } = editIdeas(ds);
    expect(add).toBe("total cost by carrier");
    expect(ideas).toContain("only 2025");
    expect(ideas).toContain("add total cost by carrier");
    expect(ideas.join(" ")).not.toMatch(/region|amount/);
  });
  it("leaves out the year idea without a date column", () => {
    const { ideas } = editIdeas({ ...ds, semantic: { ...ds.semantic, time_column: null } } as unknown as Dataset);
    expect(ideas.some((i) => i.startsWith("only "))).toBe(false);
  });
});
