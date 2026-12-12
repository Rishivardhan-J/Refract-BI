import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { deleteDataset, getDataset, listDatasets, loadSample, uploadDataset } from "../lib/api";
import { useApp } from "../lib/store";

export function DataSource() {
  const qc = useQueryClient();
  const setDataset = useApp((s) => s.setDataset);
  const current = useApp((s) => s.dataset);
  const input = useRef<HTMLInputElement>(null);
  const list = useQuery({ queryKey: ["datasets"], queryFn: listDatasets, retry: false });

  const onDone = (d: Awaited<ReturnType<typeof loadSample>>) => {
    setDataset(d);
    qc.invalidateQueries({ queryKey: ["datasets"] });
  };
  const upload = useMutation({ mutationFn: uploadDataset, onSuccess: onDone });
  const sample = useMutation({ mutationFn: loadSample, onSuccess: onDone });
  const open = useMutation({ mutationFn: getDataset, onSuccess: (d) => setDataset(d) });
  const [confirming, setConfirming] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: deleteDataset,
    onSuccess: (_r, id) => {
      setConfirming(null);
      if (current?.id === id) setDataset(null);
      qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
  const busy = upload.isPending || sample.isPending;
  const err = (upload.error ?? sample.error ?? open.error ?? remove.error) as Error | null;

  return (
    <section aria-label="Data source" className="rounded-xl border border-border bg-surface p-4">
      <h2 className="mb-3 text-sm font-semibold text-muted">DATA</h2>
      <div
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) upload.mutate(f); }}
        className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border p-4 text-center"
      >
        <p className="text-sm">Drop a CSV or Excel file</p>
        <input ref={input} type="file" accept=".csv,.tsv,.xlsx,.xls" className="sr-only" aria-label="Upload file"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
        <div className="flex flex-wrap justify-center gap-2">
          <button disabled={busy} onClick={() => input.current?.click()}
            className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium whitespace-nowrap text-accent-fg disabled:opacity-50">
            {upload.isPending ? "Profiling…" : "Choose file"}
          </button>
          {["sales", "logistics", "retail", "messy_sales"].map((name) => (
            <button key={name} disabled={busy} onClick={() => sample.mutate(name)}
              className="rounded-md border border-border px-3 py-1.5 text-sm capitalize whitespace-nowrap hover:bg-surface-2 disabled:opacity-50">
              {sample.isPending && sample.variables === name ? "Loading…" : `Sample: ${name.replace("_", " ")}`}
            </button>
          ))}
        </div>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-danger">{err.message}</p>}
      {list.data && list.data.length > 0 && (
        <ul className="mt-3 space-y-1">
          {list.data.slice(0, 6).map((d) => (
            <li key={d.id} className="flex items-center gap-1">
              <button onClick={() => open.mutate(d.id)} aria-current={current?.id === d.id}
                className={`min-w-0 flex-1 rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-2 ${current?.id === d.id ? "bg-surface-2 font-medium" : ""}`}>
                <span className="block truncate">{d.name} <span className="text-muted">· {d.rows.toLocaleString()} rows</span></span>
              </button>
              {confirming === d.id ? (
                <span className="flex shrink-0 items-center gap-1 text-xs">
                  <button onClick={() => remove.mutate(d.id)} disabled={remove.isPending}
                    className="rounded border border-danger px-1.5 py-0.5 text-danger" aria-label={`Confirm deleting ${d.name}`}>Delete</button>
                  <button onClick={() => setConfirming(null)} className="rounded border border-border px-1.5 py-0.5">Keep</button>
                </span>
              ) : (
                <button onClick={() => setConfirming(d.id)} aria-label={`Delete ${d.name} and everything built on it`}
                  title="Delete this dataset, its dashboards, share links and history" className="shrink-0 rounded px-1.5 py-1 text-xs text-muted hover:bg-surface-2 hover:text-danger">Delete</button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
