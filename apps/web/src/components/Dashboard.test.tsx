import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Answer, Changes, Dataset } from "../lib/api";
import type { Turn } from "../lib/store";
import { AnswerCard } from "./AnswerCard";
import { ChangesView } from "./dashboard/ChangesBanner";
import { FilterBar } from "./dashboard/FilterBar";
import { Inspector } from "./dashboard/Inspector";

const wrap = (n: React.ReactNode) => <QueryClientProvider client={new QueryClient()}>{n}</QueryClientProvider>;
const base = {
  question: "q", title: "Total amount by region", chart: { mark: "table" }, sql: "SELECT 1", explanation: [], assumptions: [],
  confidence: 1, source: "rules", columns: ["a"], rows: [[1]], truncated: false, timings: {},
  verification: { status: "verified", reason: "ok" },
} as unknown as Answer;
const turn = (a: Answer): Turn => ({ id: "r", runId: "r", question: "q", steps: [], status: "done", answer: a });

describe("Pin", () => {
  it("is offered for an answer built from metric definitions", () => {
    const html = renderToString(wrap(<AnswerCard turn={turn({ ...base, ir: { metrics: ["m"], dimensions: [], filters: [], sort: [], limit: 10 } } as Answer)} onChoose={() => 0} />));
    expect(html).toContain(">Pin<");
    expect(html).not.toMatch(/<button[^>]*disabled[^>]*>Pin</);
  });
  it("is disabled, with the reason, for custom SQL", () => {
    const html = renderToString(wrap(<AnswerCard turn={turn({ ...base, custom_sql: true, ir: null })} onChoose={() => 0} />));
    expect(html).toMatch(/<button[^>]*disabled[^>]*>Pin</);
    expect(html).toContain("Custom SQL answers can&#x27;t be pinned");
  });
  it("can be hidden entirely", () => {
    const html = renderToString(wrap(<AnswerCard turn={turn(base)} onChoose={() => 0} pinTo={null} />));
    expect(html).not.toContain(">Pin<");
  });
});

const semantic = {
  table: "sales", time_column: "order_date",
  metrics: [{ name: "total_amount", label: "Total amount", agg: "sum", column: "amount" }, { name: "row_count", label: "Number of rows", agg: "count", column: null }],
  dimensions: [{ name: "region", label: "region", kind: "categorical", sample_values: [] }, { name: "order_date", label: "order date", kind: "temporal", sample_values: [] }],
} as Dataset["semantic"];
const kinds = { region: "categorical", order_date: "temporal" };
const t = {
  id: "t1", query: { metrics: ["total_amount"], dimensions: ["region"], filters: [], sort: [], limit: 1000 },
  chart: { mark: "bar" as const, x: "region", y: "total_amount", title: "By region" }, layout: { x: 0, y: 0, w: 6, h: 4 },
};

describe("Inspector", () => {
  it("applies nothing until something changes, then emits the typed patches", async () => {
    const onApply = vi.fn();
    render(<Inspector tile={t} semantic={semantic} kinds={kinds} busy={false} error={null} onApply={onApply} onClose={() => 0} onRemove={() => 0} />);
    const apply = screen.getByRole("button", { name: "Apply" });
    expect(apply).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText("Chart type"), "table");
    await userEvent.clear(screen.getByLabelText("Title"));
    await userEvent.type(screen.getByLabelText("Title"), "Regions");
    expect(apply).toBeEnabled();
    await userEvent.click(apply);
    expect(onApply).toHaveBeenCalledWith([
      { op: "set_mark", id: "t1", mark: "table" }, { op: "set_title", id: "t1", title: "Regions" }]);
  });
  it("offers date grouping only when a date is selected, and won't apply without a measure", async () => {
    render(<Inspector tile={t} semantic={semantic} kinds={kinds} busy={false} error={null} onApply={() => 0} onClose={() => 0} onRemove={() => 0} />);
    expect(screen.queryByLabelText("Date grouping")).toBeNull();
    await userEvent.click(screen.getByLabelText("order date"));
    expect(screen.getByLabelText("Date grouping")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Total amount"));
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
  });
  it("surfaces a server refusal", () => {
    render(<Inspector tile={t} semantic={semantic} kinds={kinds} busy={false} error="a line chart needs a date" onApply={() => 0} onClose={() => 0} onRemove={() => 0} />);
    expect(screen.getByRole("alert")).toHaveTextContent("needs a date");
  });
});

describe("FilterBar", () => {
  it("renders saved filters with their state and lets the owner clear them", async () => {
    const onValues = vi.fn();
    const spec = { version: "0" as const, title: "d", tiles: [], filters: [{ id: "r", field: "region", type: "multiselect" as const, label: "Region" }] };
    render(wrap(<FilterBar spec={spec} kinds={kinds} values={{ r: ["West"] }} onValues={onValues} scope="d1" version={0}
      fetchValues={async () => ({ kind: "categorical", values: ["West", "East"], truncated: false })} editable onAdd={() => 0} onRemove={() => 0} />));
    expect(screen.getByText("West")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear all" }));
    expect(onValues).toHaveBeenCalledWith({ r: null });
    expect(screen.getByLabelText("Add filter")).toBeInTheDocument();
  });
  it("a shared (read-only) viewer can filter but not add or remove filters", () => {
    const spec = { version: "0" as const, title: "d", tiles: [], filters: [{ id: "r", field: "region", type: "multiselect" as const }] };
    render(wrap(<FilterBar spec={spec} kinds={kinds} values={{}} onValues={() => 0} scope="s" version={0}
      fetchValues={async () => ({ kind: "categorical", values: [], truncated: false })} />));
    expect(screen.queryByLabelText("Add filter")).toBeNull();
    expect(screen.queryByLabelText(/Remove filter/)).toBeNull();
    expect(screen.queryByText("Save as default")).toBeNull();
  });
});

describe("ChangesView", () => {
  const c: Changes = {
    changed: true, from_version: 3, to_version: 4, reverted: false,
    entries: [{ version: 4, kind: "refresh", description: "Refreshed from next.csv",
      report: { ok: true, filename: "next.csv", checks: [{ name: "column x", status: "warn", detail: "new column 'x' is not covered by the cleaning recipe" }], ops: [], rows_before: 1500, rows_after: 1800 } }],
    tiles: [{ tile_id: "t1", title: "Revenue", kind: "value", before: 1000, after: 1250, rows_before: 1, rows_after: 1 }],
  };
  it("says what changed, with numbers, warnings and a way to acknowledge", async () => {
    const onDismiss = vi.fn();
    render(<ChangesView c={c} onDismiss={onDismiss} />);
    expect(screen.getByText(/v3 → v4/)).toBeInTheDocument();
    expect(screen.getByText(/1,500 → 1,800 rows/)).toBeInTheDocument();
    expect(screen.getByText(/not covered by the cleaning recipe/)).toBeInTheDocument();
    expect(screen.getByText(/\+25\.0%/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Got it" }));
    expect(onDismiss).toHaveBeenCalled();
  });
  it("is honest when nothing visible moved", () => {
    render(<ChangesView c={{ ...c, tiles: [] }} onDismiss={() => 0} />);
    expect(screen.getByText("No chart's numbers changed.")).toBeInTheDocument();
  });
});
