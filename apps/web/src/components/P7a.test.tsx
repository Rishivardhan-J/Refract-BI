import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Answer, Dataset } from "../lib/api";
import { useApp, type Turn } from "../lib/store";
import { AnswerCard } from "./AnswerCard";
import { GuideStrip } from "./GuideStrip";
import { VerificationBadge } from "./VerificationBadge";
import { Welcome } from "./Welcome";

const wrap = (n: React.ReactNode) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{n}</QueryClientProvider>;
const ds = { id: "d", version: 1, semantic: { metrics: [], dimensions: [], time_column: null }, profile: { columns: [] } } as unknown as Dataset;

beforeEach(() => {
  useApp.setState({ dataset: null, turns: [], tour: false });
  try { localStorage.clear(); } catch { /* ignore */ }
  vi.restoreAllMocks();
});

describe("Welcome", () => {
  it("shows what Refract does and every sample, even if the sample list can't load", async () => {
    vi.spyOn(window, "fetch").mockRejectedValue(new TypeError("down"));
    render(wrap(<Welcome />));
    expect(screen.getByText("One question in. Every view out.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use this sample: Retail orders" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use this sample: SaaS subscriptions" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Take the 60-second tour" })).toBeInTheDocument();
  });
});

describe("VerificationBadge", () => {
  it("uses a different tone for a caveat than for an unverified answer", () => {
    render(<><VerificationBadge status="caveat" reason="r1" /><VerificationBadge status="unverified" reason="r2" /></>);
    expect(screen.getByText("Caveat").className).toContain("text-warn");
    expect(screen.getByText("Unverified").className).toContain("text-danger");
  });
});

describe("Clarify answers", () => {
  it("offer the measures as buttons that ask", async () => {
    const onAsk = vi.fn();
    const turn: Turn = { id: "r", runId: "r", question: "how is it going", steps: [], status: "clarify", message: "I couldn't tell which measure you mean.",
      choices: [{ name: "total_amount", label: "Total amount" }] };
    render(wrap(<AnswerCard turn={turn} onChoose={() => 0} onAsk={onAsk} />));
    await userEvent.click(screen.getByRole("button", { name: "Total amount" }));
    expect(onAsk).toHaveBeenCalledWith("What is the total amount?");
  });
  it("shows a caveat reason in the warning tone and the budget note in plain words", () => {
    const a = { title: "T", chart: { mark: "table" }, sql: "", explanation: [], assumptions: [], source: "rules", columns: ["a"], rows: [[1]],
      truncated: false, timings: {}, verification: { status: "caveat", reason: "Mentions West but isn't filtered." },
      usage: { calls: 0, tokens: 0, cost_usd: 0, degraded: true } } as unknown as Answer;
    render(wrap(<AnswerCard turn={{ id: "r", runId: "r", question: "q", steps: [], status: "done", answer: a }} onChoose={() => 0} />));
    expect(screen.getByText("Mentions West but isn't filtered.").className).toContain("text-warn");
    expect(screen.getByText(/AI budget was reached/)).toBeInTheDocument();
  });
});

describe("GuideStrip", () => {
  it("suggests a first question, and can be dismissed for good", async () => {
    const { unmount } = render(<GuideStrip ds={ds} onAsk={() => 0} />);
    expect(screen.getByText(/Pick a suggested question/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Pick a suggested question/)).toBeNull();
    unmount();
    render(<GuideStrip ds={ds} onAsk={() => 0} />);
    expect(screen.queryByRole("region", { name: "Next step" })).toBeNull();
  });
  it("walks the tour: ask, then why, then dashboards", async () => {
    const onAsk = vi.fn();
    useApp.setState({ tour: true });
    const { rerender } = render(<GuideStrip ds={ds} onAsk={onAsk} />);
    await userEvent.click(screen.getByRole("button", { name: /Total amount by region/ }));
    expect(onAsk).toHaveBeenCalledWith("Total amount by region");
    useApp.setState({ turns: [{ id: "1", runId: "1", question: "q", steps: [], status: "done", answer: {} as Answer }] });
    rerender(<GuideStrip ds={ds} onAsk={onAsk} />);
    expect(screen.getByText("Tour 2 of 3")).toBeInTheDocument();
    useApp.setState({ turns: [{ id: "2", runId: "2", question: "q", steps: [], status: "done", why: {} as never }] });
    rerender(<GuideStrip ds={ds} onAsk={onAsk} />);
    expect(screen.getByText("Tour 3 of 3")).toBeInTheDocument();
  });
});

describe("Personal-data panel", () => {
  const profileDs = (privacy: Record<string, boolean>) => ({
    id: "d", name: "people", version: 1, privacy,
    profile: { row_count: 10, duplicate_rows: 0, columns: [
      { name: "contact_email", kind: "text", pii: "email", null_count: 0, distinct_count: 10 },
      { name: "region", kind: "categorical", pii: null, null_count: 0, distinct_count: 2 }] },
    semantic: { metrics: [], dimensions: [{ name: "region", label: "Region", kind: "categorical", sample_values: [], private: false }] },
  }) as unknown as Dataset;
  it("starts unchecked for a free-text personal column (it is not a dimension, so the layer can't say it is hidden)", async () => {
    const { ProfileView } = await import("./ProfileView");
    render(wrap(<ProfileView ds={profileDs({})} />));
    expect(screen.getByRole("checkbox", { name: /Send examples to the AI/ })).not.toBeChecked();
  });
  it("is checked only after the owner opts in", async () => {
    const { ProfileView } = await import("./ProfileView");
    render(wrap(<ProfileView ds={profileDs({ contact_email: true })} />));
    expect(screen.getByRole("checkbox", { name: /Send examples to the AI/ })).toBeChecked();
  });
});
