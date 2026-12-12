import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { ProfileView } from "../components/ProfileView";
import type { Dataset } from "./api";
import { tabKeys, useDialogFocus } from "./a11y";

function Dialog({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useDialogFocus(ref, onClose);
  return (<div ref={ref} tabIndex={-1} role="dialog" aria-label="d"><button>one</button><button>two</button></div>);
}

describe("useDialogFocus", () => {
  it("moves focus in, wraps Tab, closes on Escape and returns focus to the opener", async () => {
    const onClose = vi.fn();
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = render(<Dialog onClose={onClose} />);
    expect(screen.getByRole("dialog")).toHaveFocus();
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "one" })).toHaveFocus();
    await userEvent.tab();
    await userEvent.tab(); // wraps from the last control back to the first
    expect(screen.getByRole("button", { name: "one" })).toHaveFocus();
    await userEvent.tab({ shift: true }); // and backwards from the first to the last
    expect(screen.getByRole("button", { name: "two" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
    unmount();
    expect(opener).toHaveFocus();
    opener.remove();
  });
});

describe("tabKeys", () => {
  const key = (k: string) => ({ key: k, preventDefault: vi.fn() }) as unknown as React.KeyboardEvent;
  it("moves with arrows (wrapping), Home and End, and ignores other keys", () => {
    const sel = vi.fn();
    tabKeys(key("ArrowRight"), 4, 3, sel); expect(sel).toHaveBeenLastCalledWith(0);
    tabKeys(key("ArrowLeft"), 4, 0, sel); expect(sel).toHaveBeenLastCalledWith(3);
    tabKeys(key("Home"), 4, 2, sel); expect(sel).toHaveBeenLastCalledWith(0);
    tabKeys(key("End"), 4, 0, sel); expect(sel).toHaveBeenLastCalledWith(3);
    sel.mockClear(); tabKeys(key("a"), 4, 0, sel); expect(sel).not.toHaveBeenCalled();
  });
});

const col = (name: string, pii: string | null = null) => ({
  name, dtype: "VARCHAR", kind: "categorical", null_count: 0, distinct_count: 3, min: null, max: null, mean: null,
  top_values: [], looks_like_id: false, suggestion: null, pii,
});
const ds = {
  id: "d1", name: "people.csv", table: "people", version: 0, history: [],
  profile: { row_count: 3, duplicate_rows: 0, sample_rows: [], columns: [col("email", "email"), col("region")] },
  semantic: { table: "people", time_column: null, metrics: [],
    dimensions: [{ name: "email", label: "email", kind: "categorical", sample_values: [], private: true },
      { name: "region", label: "region", kind: "categorical", sample_values: [], private: false }] },
} as unknown as Dataset;

describe("ProfileView personal data", () => {
  it("flags personal columns and offers examples as an opt-in that starts off", () => {
    render(<QueryClientProvider client={new QueryClient()}><ProfileView ds={ds} /></QueryClientProvider>);
    expect(screen.getByRole("group", { name: "Personal data" })).toBeInTheDocument();
    expect(screen.getByText("personal")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Send examples to the AI/ })).not.toBeChecked();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1); // region is not personal: nothing to ask
  });
});
