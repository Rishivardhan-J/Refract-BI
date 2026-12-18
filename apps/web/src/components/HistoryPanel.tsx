import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { getRecipe, redoDataset, refreshDataset, undoDataset, type Dataset, type RefreshReport } from "../lib/api";
import { canRedo, canUndo, fileSafeName } from "../lib/clean";
import { useApp } from "../lib/store";
import { friendly } from "../lib/errors";

const ICON = { pass: "✓", warn: "!", fail: "✗" } as const;

function Report({ r }: { r: RefreshReport }) {
  return (
    <div role="status" className={`mt-2 rounded-lg border p-2 text-xs ${r.ok ? "border-accent" : "border-danger"}`}>
      <p className={`font-medium ${r.ok ? "" : "text-danger"}`}>
        {r.ok ? `Refreshed from ${r.filename}: ${r.rows_before.toLocaleString()} → ${r.rows_after.toLocaleString()} rows` : `Refresh refused (${r.filename}): nothing was changed`}
      </p>
      <ul className="mt-1 space-y-0.5" aria-label="Data contract checks">
        {r.checks.map((c, i) => (
          <li key={i} className={c.status === "fail" ? "text-danger" : "text-muted"}>{ICON[c.status]} {c.detail}</li>
        ))}
      </ul>
      {r.ok && r.ops.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-muted" aria-label="Replayed steps">
          {r.ops.map((o, i) => <li key={i}>↻ {o.description} ({o.affected_rows.toLocaleString()} rows)</li>)}
        </ul>
      )}
    </div>
  );
}

export function HistoryPanel({ ds }: { ds: Dataset }) {
  const qc = useQueryClient();
  const updateDataset = useApp((s) => s.updateDataset);
  const input = useRef<HTMLInputElement>(null);
  const [report, setReport] = useState<RefreshReport | null>(null);
  const after = (d: Dataset) => { updateDataset(d); qc.invalidateQueries({ queryKey: ["datasets"] }); };
  const undo = useMutation({ mutationFn: () => undoDataset(ds.id), onSuccess: after });
  const redo = useMutation({ mutationFn: () => redoDataset(ds.id), onSuccess: after });
  const refresh = useMutation({
    mutationFn: (f: File) => refreshDataset(ds.id, f),
    onSuccess: (r) => { setReport(r.report); if (r.ok) after(r.dataset); },
  });
  const exportRecipe = useMutation({
    mutationFn: () => getRecipe(ds.id),
    onSuccess: (rec) => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(rec, null, 2)], { type: "application/json" }));
      const a = Object.assign(document.createElement("a"), { href: url, download: `${fileSafeName(ds.name)}_recipe_v${rec.version}.json` });
      a.click();
      URL.revokeObjectURL(url);
    },
  });
  const err = (undo.error ?? redo.error ?? refresh.error ?? exportRecipe.error) as Error | null;
  const head = ds.version;

  return (
    <section aria-label="Version history" className="rounded-xl border border-border bg-surface p-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-muted">HISTORY</h2>
        <div className="flex gap-1">
          <button onClick={() => undo.mutate()} disabled={!canUndo(ds) || undo.isPending}
            className="rounded-md border border-border px-2 py-0.5 text-xs hover:bg-surface-2 disabled:opacity-40">Undo</button>
          <button onClick={() => redo.mutate()} disabled={!canRedo(ds) || redo.isPending}
            className="rounded-md border border-border px-2 py-0.5 text-xs hover:bg-surface-2 disabled:opacity-40">Redo</button>
        </div>
      </div>
      <ol className="mt-2 max-h-56 space-y-1 overflow-auto text-xs" aria-label="Transform log">
        {[...ds.history].reverse().map((h) => (
          <li key={h.version} aria-current={h.version === head ? "step" : undefined}
            className={`rounded-md px-2 py-1 ${h.version === head ? "bg-surface-2 font-medium" : ""} ${h.version > head ? "opacity-50" : ""}`}>
            <span className="text-muted">v{h.version}</span> {h.description}
            {h.kind !== "upload" && <span className="text-muted"> · {h.affected_rows.toLocaleString()} rows</span>}
            {h.version > head && <span className="text-muted"> (undone)</span>}
          </li>
        ))}
      </ol>
      <div className="mt-3 flex flex-wrap gap-2">
        <button onClick={() => exportRecipe.mutate()} disabled={exportRecipe.isPending}
          className="rounded-md border border-border px-2 py-1 text-xs hover:bg-surface-2 disabled:opacity-50">Export recipe</button>
        <input ref={input} type="file" accept=".csv,.tsv,.xlsx,.xls" className="sr-only" aria-label="Upload a new version"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) refresh.mutate(f); e.target.value = ""; }} />
        <button onClick={() => input.current?.click()} disabled={refresh.isPending}
          className="rounded-md border border-border px-2 py-1 text-xs hover:bg-surface-2 disabled:opacity-50">
          {refresh.isPending ? "Replaying recipe…" : "Upload new version"}
        </button>
      </div>
      <p className="mt-1 text-xs text-muted">A new export of the same report replays your approved steps and checks the data still fits.</p>
      {err && <p role="alert" className="mt-2 text-xs text-danger">{friendly(err)}</p>}
      {report && <Report r={report} />}
    </section>
  );
}
