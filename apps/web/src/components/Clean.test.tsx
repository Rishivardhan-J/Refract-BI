import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Dataset } from "../lib/api";
import { CleanPanel } from "./CleanPanel";
import { HistoryPanel } from "./HistoryPanel";

const entry = (version: number, kind: "upload" | "op", description: string) =>
  ({ version, kind, description, op: null, affected_rows: 5, row_count: 10, created_at: "", filename: null, report: null });
const ds = {
  id: "d1", name: "messy.csv", table: "messy", version: 1,
  history: [entry(0, "upload", "Uploaded messy.csv"), entry(1, "op", "Trim extra spaces in 'region'"), entry(2, "op", "Drop column 'x'")],
} as unknown as Dataset;

const wrap = (n: React.ReactNode) => renderToString(<QueryClientProvider client={new QueryClient()}>{n}</QueryClientProvider>);

describe("cleaning UI", () => {
  it("offers a scan and explains that nothing changes without approval", () => {
    const html = wrap(<CleanPanel ds={ds} />);
    expect(html).toContain("Find issues");
    expect(html).toContain("Nothing is applied until you approve");
  });
  it("shows the transform log with the head marked and later steps as undone", () => {
    const html = wrap(<HistoryPanel ds={ds} />);
    expect(html).toContain("Trim extra spaces");
    expect(html).toContain('aria-current="step"');
    expect(html).toContain("(undone)");
    expect(html).toContain("Export recipe");
    expect(html).toContain("Upload new version");
  });
});
