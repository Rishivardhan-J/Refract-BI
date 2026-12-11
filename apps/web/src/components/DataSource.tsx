import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { getDataset, listDatasets, loadSample, uploadDataset } from "../lib/api";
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
  const busy = upload.isPending || sample.isPending;
  const err = (upload.error ?? sample.error ?? open.error) as Error | null;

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
            <li key={d.id}>
              <button onClick={() => open.mutate(d.id)} aria-current={current?.id === d.id}
                className={`w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-surface-2 ${current?.id === d.id ? "bg-surface-2 font-medium" : ""}`}>
                {d.name} <span className="text-muted">· {d.rows.toLocaleString()} rows</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
