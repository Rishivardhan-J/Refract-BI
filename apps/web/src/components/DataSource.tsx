import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { deleteDataset, getDataset, listDatasets, loadSample, uploadDataset } from "../lib/api";
import { useApp } from "../lib/store";
import { ApiError, friendly } from "../lib/errors";
import { FALLBACK_SAMPLES } from "../lib/samples";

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
  const [over, setOver] = useState(false);
  const [localErr, setLocalErr] = useState<string | null>(null);
  const upload = useMutation({ mutationFn: uploadDataset, onSuccess: onDone });
  /** Obvious problems are caught here, before a 50 MB upload that would only be refused. */
  const send = (f: File) => {
    setLocalErr(null);
    if (!/\.(csv|tsv|txt|xlsx|xls)$/i.test(f.name)) return setLocalErr(friendly(new ApiError("unsupported file type", 400)));
    if (f.size === 0) return setLocalErr(friendly(new ApiError("file is empty", 400)));
    if (f.size > 50 * 1024 * 1024) return setLocalErr(friendly(new ApiError("file exceeds limit", 413)));
    upload.mutate(f);
  };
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
  const message = localErr ?? (err ? friendly(err) : null);

  return (
    <section aria-label="Data source" className="rounded-xl border border-border bg-surface p-4">
      <h2 className="mb-3 text-sm font-semibold text-muted">DATA</h2>
      <div
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) send(f); }}
        className={`flex flex-col items-center gap-2 rounded-lg border border-dashed p-4 text-center ${over ? "border-accent bg-surface-2" : "border-border"}`}
      >
        <p className="text-sm">Drop a CSV or Excel file here</p>
        <p className="-mt-1 text-xs text-muted">.csv, .tsv or .xlsx, up to 50 MB</p>
        <input ref={input} type="file" accept=".csv,.tsv,.xlsx,.xls" className="sr-only" aria-label="Upload file"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) send(f); e.target.value = ""; }} />
        <button disabled={busy} onClick={() => input.current?.click()}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium whitespace-nowrap text-accent-fg disabled:opacity-50">
          {upload.isPending ? "Profiling…" : "Choose file"}
        </button>
        {current && (
          <div className="mt-1 w-full border-t border-border pt-2">
            <p className="text-xs text-muted">Or try a sample</p>
            <div className="mt-1.5 flex flex-wrap justify-center gap-1.5">
              {FALLBACK_SAMPLES.map(({ name, title }) => (
                <button key={name} disabled={busy} onClick={() => sample.mutate(name)}
                  className="rounded-md border border-border px-2 py-1 text-xs whitespace-nowrap hover:bg-surface-2 disabled:opacity-50">
                  {sample.isPending && sample.variables === name ? "Loading…" : title}</button>
              ))}
            </div>
          </div>)}
      </div>
      {message && <p role="alert" className="mt-2 text-sm text-danger">{message}</p>}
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
