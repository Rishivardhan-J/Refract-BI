import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../lib/api";
import type { Dataset, Feedback, WhyEvent } from "../lib/api";
import { applyEvent, type Turn } from "../lib/store";
import { followUps } from "../lib/suggest";
import { FeedbackBar } from "./FeedbackBar";
import { FeedbackPanel } from "./FeedbackPanel";
import { WhyView } from "./WhyView";

vi.mock("../lib/api", async (orig) => ({ ...(await orig<typeof import("../lib/api")>()), getFeedback: vi.fn(), putFeedback: vi.fn(),
  listFeedback: vi.fn(), triageFeedback: vi.fn(), exportFeedback: vi.fn() }));

vi.mock("./ChartBody", () => ({ ChartBody: () => <div data-testid="chart" />, DataTable: () => null }));

const wrap = (n: React.ReactNode) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{n}</QueryClientProvider>;

const ds = {
  id: "d1", name: "retail", table: "retail", version: 0,
  semantic: {
    table: "retail", time_column: "order_date",
    metrics: [{ name: "total_amount", label: "Total amount", agg: "sum", column: "amount" }, { name: "avg_amount", label: "Average amount", agg: "avg", column: "amount" }],
    dimensions: [{ name: "order_date", label: "order date", kind: "temporal", sample_values: [] },
      { name: "region", label: "region", kind: "categorical", sample_values: [] }, { name: "channel", label: "channel", kind: "categorical", sample_values: [] }],
  },
} as unknown as Dataset;

const why: WhyEvent = {
  question: "Why did revenue drop?", dataset_version: 0, ir: { metrics: ["total_amount"], dimensions: [], filters: [], sort: [], limit: 1000 } as never,
  result: {
    metric: "total_amount", metric_label: "Total amount", agg: "sum", additive: true, grain: "month",
    current: { start: "2025-11-01", end: "2025-11-30", label: "Nov 2025" }, previous: { start: "2025-10-01", end: "2025-10-31", label: "Oct 2025" },
    before: 156834, after: 133910, delta: -22923, pct: -0.146, direction: "down", asked_direction: "down", routine: false, typical_pct: 0.05, z: 3,
    drivers: [{ claim_id: "d:region:West", dimension: "region", dimension_label: "region", value: "West", before: 42704, after: 16527, delta: -26177, share: 1.14, excess: 0.8, drill: null, path: [["region", "West"]] }],
    tables: [{ dimension: "region", label: "region", score: 0.8, segments: [
      { dimension: "region", value: "West", before: 42704, after: 16527, delta: -26177, share: 1.14, base_share: 0.27, excess: 0.8, mix: null, rate: null },
      { dimension: "region", value: "North", before: 40000, after: 43000, delta: 3000, share: -0.13, base_share: 0.25, excess: -0.38, mix: null, rate: null }] }],
    claims: [{ id: "total", summary: "Total amount was 156,834 in Oct 2025 and 133,910 in Nov 2025.", queries: [{ label: "Total amount, Nov 2025", ir: {}, sql: "SELECT SUM(amount) FROM retail" }] },
      { id: "d:region:West", summary: "region: West: 42,704 → 16,527", queries: [] }],
    filters_note: null, assumptions: [], notes: ["Dec 2025 is incomplete (data ends 2025-12-12), so it was left out."],
    verdict: { status: "verified", reason: "ok", checks: [{ name: "reconcile:region", status: "pass", detail: "region: segment changes add up to the total change (−22,923)." }] },
    narration: [{ text: "Total amount fell from 156,834 in Oct 2025 to 133,910 in Nov 2025.", claims: ["total"] },
      { text: "region: West went from 42,704 to 16,527.", claims: ["d:region:West"] }], narration_source: "template",
  },
};

beforeEach(() => vi.clearAllMocks());

describe("run events", () => {
  it("a why event completes the turn with the analysis", () => {
    const t: Turn = { id: "r", runId: "r", question: "q", steps: [], status: "running" };
    const out = applyEvent(t, { type: "why", data: why });
    expect(out.status).toBe("done");
    expect(out.why?.result.metric).toBe("total_amount");
  });
});

describe("follow-ups", () => {
  const ans = (o: object) => ({ ir: { metrics: ["total_amount"], dimensions: ["region"], filters: [], sort: [], limit: 1000, ...o }, custom_sql: false });
  it("suggest the trend, another breakdown and the top N", () => {
    expect(followUps(ans({}) as never, ds)).toEqual(["Total amount by month", "Total amount by channel", "Top 5 region by total amount"]);
  });
  it("don't repeat what was just asked and skip custom SQL", () => {
    const out = followUps(ans({ dimensions: ["order_date", "channel"] }) as never, ds);
    expect(out).not.toContain("Total amount by month");
    expect(out.some((q) => q.includes("by region"))).toBe(true);
    expect(followUps({ ir: null, custom_sql: true } as never, ds)).toEqual([]);
  });
});

describe("WhyView", () => {
  it("shows the change, who drove it, and the query behind a sentence on demand", async () => {
    render(wrap(<WhyView e={why} showFeedback={false} />));
    expect(screen.getByRole("heading", { level: 4 })).toHaveTextContent("Total amount fell 14.6%: Oct 2025 → Nov 2025");
    expect(screen.getByLabelText(/^Change:/)).toHaveTextContent("−22,923");
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.getByText(/Dec 2025 is incomplete/)).toBeInTheDocument();
    expect(screen.queryByText("SELECT SUM(amount) FROM retail")).not.toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: /Show the query behind/ })[0]);
    expect(screen.getByRole("region", { name: "Query behind this claim" })).toBeInTheDocument();
    await userEvent.click(screen.getByText("Total amount, Nov 2025"));
    expect(screen.getByText("SELECT SUM(amount) FROM retail")).toBeVisible();
  });
  it("offers the data as a table alternative to the chart", async () => {
    render(wrap(<WhyView e={why} showFeedback={false} />));
    await userEvent.click(screen.getByRole("button", { name: "Data" }));
    expect(screen.getAllByRole("table")[0]).toHaveTextContent("West");
  });
  it("says so when the change is routine, with no cause named", () => {
    const e = { ...why, result: { ...why.result, routine: true, drivers: [], narration: [{ text: "That is within the usual swing.", claims: ["total"] }] } };
    render(wrap(<WhyView e={e} showFeedback={false} />));
    expect(screen.getByText("That is within the usual swing.")).toBeInTheDocument();
  });
});

const fb = (o: Partial<Feedback> = {}): Feedback => ({
  id: "f1", dataset_id: "d1", dataset_name: "retail", run_id: "r1", dataset_version: 0, kind: "answer", verdict: "down", question: "revenue by region",
  reasons: ["wrong_number"], comment: "too low", snapshot: { sql: "SELECT 1", table: "retail", verification: { status: "verified" } }, triage: "new",
  expected: null, created_at: "", updated_at: "", ...o,
});

describe("FeedbackBar", () => {
  it("records a thumbs-up in one click", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(null);
    vi.mocked(api.putFeedback).mockResolvedValue(fb({ verdict: "up", reasons: [], comment: "" }));
    render(wrap(<FeedbackBar runId="r1" />));
    await userEvent.click(screen.getByRole("button", { name: "Good answer" }));
    expect(api.putFeedback).toHaveBeenCalledWith("r1", { verdict: "up" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Good answer" })).toHaveAttribute("aria-pressed", "true"));
    expect(screen.getByRole("status")).toHaveTextContent("Thanks");
  });
  it("a thumbs-down asks what was wrong, and sends reasons and a comment", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(null);
    vi.mocked(api.putFeedback).mockResolvedValueOnce(fb({ reasons: [], comment: "" })).mockResolvedValueOnce(fb());
    render(wrap(<FeedbackBar runId="r1" />));
    await userEvent.click(screen.getByRole("button", { name: "Wrong or unhelpful" }));
    expect(api.putFeedback).toHaveBeenLastCalledWith("r1", { verdict: "down", reasons: [], comment: "" });
    await userEvent.click(await screen.findByLabelText("The number is wrong"));
    await userEvent.type(screen.getByLabelText("What's wrong?"), "too low");
    await userEvent.click(screen.getByRole("button", { name: "Send feedback" }));
    expect(api.putFeedback).toHaveBeenLastCalledWith("r1", { verdict: "down", reasons: ["wrong_number"], comment: "too low" });
  });
  it("shows an error instead of failing silently", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(null);
    vi.mocked(api.putFeedback).mockRejectedValue(new Error("run not found"));
    render(wrap(<FeedbackBar runId="r1" />));
    await userEvent.click(screen.getByRole("button", { name: "Good answer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Run not found.");
  });
});

describe("FeedbackPanel", () => {
  it("lists feedback and accepts an item with the corrected SQL", async () => {
    vi.mocked(api.listFeedback).mockResolvedValue([fb()]);
    vi.mocked(api.triageFeedback).mockResolvedValue(fb({ triage: "accepted" }));
    render(wrap(<FeedbackPanel ds={ds} />));
    expect(await screen.findByText("“revenue by region”")).toBeInTheDocument();
    expect(screen.getByText(/The number is wrong/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Correct SQL"), "SELECT region, SUM(amount) FROM retail GROUP BY 1");
    await userEvent.click(screen.getByRole("button", { name: "Accept as eval case" }));
    expect(api.triageFeedback).toHaveBeenCalledWith("f1", { expected: { kind: "sql", sql: "SELECT region, SUM(amount) FROM retail GROUP BY 1" }, triage: "accepted" });
  });
  it("shows the server's reason when SQL is refused, and an empty state", async () => {
    vi.mocked(api.listFeedback).mockResolvedValue([fb()]);
    vi.mocked(api.triageFeedback).mockRejectedValue(new Error("that SQL does not run on this dataset"));
    render(wrap(<FeedbackPanel ds={ds} />));
    await userEvent.type(await screen.findByLabelText("Correct SQL"), "SELECT nope");
    await userEvent.click(screen.getByRole("button", { name: "Accept as eval case" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("does not run");
  });
  it("is empty and helpful with no feedback", async () => {
    vi.mocked(api.listFeedback).mockResolvedValue([]);
    render(wrap(<FeedbackPanel ds={ds} />));
    expect(await screen.findByText(/No feedback yet/)).toBeInTheDocument();
  });
});
