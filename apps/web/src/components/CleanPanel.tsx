import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { applyCleaning, planCleaning, type CleaningPlan, type Dataset, type PlanItem } from "../lib/api";
import { approvedOps, KIND_LABEL, safeIds, sampleLine } from "../lib/clean";
import { useApp } from "../lib/store";
import { fmt } from "../lib/vega";
import { friendly } from "../lib/errors";

function Card({ item, state, onSet }: { item: PlanItem; state: "approved" | "rejected" | "pending"; onSet: (s: "approved" | "rejected" | "pending") => void }) {
  const p = item.preview;
  return (
    <li className={`rounded-lg border p-3 ${state === "approved" ? "border-accent" : "border-border"} ${state === "rejected" ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium">{item.description}</p>
          <p className="text-xs text-muted">{item.rationale}</p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full bg-surface-2 px-2 py-0.5 text-xs">{KIND_LABEL[item.kind] ?? item.kind}</span>
          <span className={`text-xs ${item.safe ? "text-accent" : "text-danger"}`}>{item.safe ? "Safe" : "Needs review"}</span>
        </div>
      </div>
      <p className="mt-2 text-xs text-muted">
        {fmt(p.affected_rows)} of {fmt(p.rows_before)} rows affected
        {p.rows_after !== p.rows_before && <> · {fmt(p.rows_before - p.rows_after)} rows removed</>}
        {p.new_nulls > 0 && <span className="text-danger"> · {fmt(p.new_nulls)} values can't be converted and would become empty</span>}
      </p>
      {p.samples.length > 0 && (
        <ul aria-label="Before and after" className="mt-1 space-y-0.5 rounded-md bg-surface-2 p-2 font-mono text-xs">
          {p.samples.map((s, i) => <li key={i}>{p.samples.length > 0 && s.column !== item.op.column && <span className="text-muted">{s.column}: </span>}{sampleLine(s)}</li>)}
        </ul>
      )}
      <div className="mt-2 flex gap-2">
        <button aria-pressed={state === "approved"} onClick={() => onSet(state === "approved" ? "pending" : "approved")}
          className={`rounded-md px-3 py-1 text-xs font-medium ${state === "approved" ? "bg-accent text-accent-fg" : "border border-border hover:bg-surface-2"}`}>
          {state === "approved" ? "Approved" : "Approve"}
        </button>
        <button aria-pressed={state === "rejected"} onClick={() => onSet(state === "rejected" ? "pending" : "rejected")}
          className="rounded-md border border-border px-3 py-1 text-xs hover:bg-surface-2">
          {state === "rejected" ? "Rejected" : "Reject"}
        </button>
      </div>
    </li>
  );
}

export function CleanPanel({ ds }: { ds: Dataset }) {
  const qc = useQueryClient();
  const updateDataset = useApp((s) => s.updateDataset);
  const [plan, setPlan] = useState<CleaningPlan | null>(null);
  const [decision, setDecision] = useState<Record<string, "approved" | "rejected">>({});
  const [done, setDone] = useState<string | null>(null);

  const find = useMutation({
    mutationFn: () => planCleaning(ds.id),
    onSuccess: (p) => { setPlan(p); setDecision({}); setDone(null); },
  });
  const apply = useMutation({
    mutationFn: (ops: ReturnType<typeof approvedOps>) => applyCleaning(ds.id, plan!.base_version, ops),
    onSuccess: (d, ops) => {
      updateDataset(d);
      qc.invalidateQueries({ queryKey: ["datasets"] });
      setDone(`Applied ${ops.length} change${ops.length === 1 ? "" : "s"}; now at version ${d.version}. Undo is in the history panel.`);
      setPlan(null);
    },
  });

  const stale = plan !== null && plan.base_version !== ds.version;
  const approved = new Set(Object.entries(decision).filter(([, v]) => v === "approved").map(([k]) => k));
  const set = (id: string, s: "approved" | "rejected" | "pending") =>
    setDecision((d) => { const n = { ...d }; if (s === "pending") delete n[id]; else n[id] = s; return n; });
  const safe = plan ? safeIds(plan) : [];
  const err = (find.error ?? apply.error) as Error | null;

  return (
    <section aria-label="Clean data" className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface p-4">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">Review before anything changes</h2>
          <p className="text-xs text-muted">Refract proposes typed, reversible steps. Nothing is applied until you approve it, and every change can be undone.</p>
        </div>
        <button onClick={() => find.mutate()} disabled={find.isPending}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg disabled:opacity-50">
          {find.isPending ? "Looking…" : plan ? "Re-scan" : "Find issues"}
        </button>
      </div>
      {err && <p role="alert" className="text-sm text-danger">{friendly(err)}</p>}
      {done && <p role="status" className="rounded-lg border border-accent p-3 text-sm">{done}</p>}
      {stale && <p role="alert" className="text-sm text-danger">The dataset changed since this scan. Re-scan to review current issues.</p>}
      {plan && plan.items.length === 0 && plan.findings.length === 0 && (
        <p className="rounded-lg border border-border bg-surface p-4 text-sm">No issues found. This data looks clean.</p>
      )}
      {plan && plan.items.length > 0 && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-muted">{plan.items.length} proposed · {safe.length} safe · reviewed by {plan.source === "rules" ? "rules" : plan.source}</p>
            <div className="flex gap-2">
              {safe.length > 0 && (
                <button onClick={() => setDecision((d) => ({ ...d, ...Object.fromEntries(safe.map((id) => [id, "approved" as const])) }))}
                  className="rounded-md border border-border px-3 py-1 text-xs hover:bg-surface-2">Approve all safe ({safe.length})</button>
              )}
              <button disabled={approved.size === 0 || apply.isPending || stale}
                onClick={() => apply.mutate(approvedOps(plan, approved))}
                className="rounded-md bg-accent px-3 py-1 text-xs font-medium text-accent-fg disabled:opacity-50">
                {apply.isPending ? "Applying…" : `Apply ${approved.size} approved`}
              </button>
            </div>
          </div>
          <ul className="space-y-2">
            {plan.items.map((i) => <Card key={i.id} item={i} state={decision[i.id] ?? "pending"} onSet={(s) => set(i.id, s)} />)}
          </ul>
          <p className="text-xs text-muted">Previews assume the steps above each one are approved; the applied result is recalculated from what you approve.</p>
        </>
      )}
      {plan?.findings.map((f) => (
        <p key={f.column + f.kind} className="rounded-lg border border-border bg-surface p-3 text-sm"><span className="font-medium">Heads up · </span>{f.detail}</p>
      ))}
      {plan?.notes.map((n, i) => <p key={i} className="text-xs text-muted">{n}</p>)}
    </section>
  );
}
