import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { createDashboard, listDashboards, type Answer } from "../lib/api";
import { pinOp, tileFromAnswer } from "../lib/dash";
import { useApp } from "../lib/store";
import { usePatch } from "../lib/useDash";
import { friendly } from "../lib/errors";

/** "Pin" on an answer: choose a dashboard (or make one) and the answer becomes a tile that holds its query IR. */
export function PinMenu({ answer, fixedDashboard }: { answer: Answer; fixedDashboard?: string }) {
  const ds = useApp((s) => s.dataset);
  const openDashboard = useApp((s) => s.openDashboard);
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("My dashboard");
  const [done, setDone] = useState<{ id: string; title: string } | null>(null);
  const root = useRef<HTMLSpanElement>(null);
  const patch = usePatch();
  const tile = tileFromAnswer(answer);
  const list = useQuery({ queryKey: ["dashboards", ds?.id], queryFn: () => listDashboards(ds!.id), enabled: open && !!ds });

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  const pin = useMutation({
    mutationFn: async (target: string | { create: string }) => {
      const t = tileFromAnswer(answer)!; // a fresh id per pin, so pinning twice makes two tiles
      let id: string;
      if (typeof target === "string") id = target;
      else id = (await createDashboard(ds!.id, target.create.trim() || "My dashboard")).id;
      const d = await patch.mutateAsync({ id, ops: [pinOp(t)], description: `Pinned “${t.chart.title ?? "chart"}”` });
      return { id: d.id, title: d.title };
    },
    onSuccess: (r) => { setDone(r); setOpen(false); void qc.invalidateQueries({ queryKey: ["dashboards"] }); },
  });

  if (!tile) {
    return (
      <button disabled title="Custom SQL answers can't be pinned yet: dashboard tiles are built from your metric definitions so they stay refreshable."
        className="rounded border border-border px-2 py-0.5 text-xs text-muted opacity-60">Pin</button>
    );
  }
  if (done) {
    return (
      <span className="flex items-center gap-1.5 text-xs" role="status">
        <span className="text-accent">Pinned to “{done.title}”</span>
        <button onClick={() => openDashboard(done.id)} className="underline">Open</button>
      </span>
    );
  }
  if (fixedDashboard) {
    return (
      <button onClick={() => pin.mutate(fixedDashboard)} disabled={pin.isPending}
        className="rounded bg-accent px-2 py-0.5 text-xs font-medium text-accent-fg disabled:opacity-50">
        {pin.isPending ? "Adding…" : "Add to dashboard"}
      </button>
    );
  }
  return (
    <span ref={root} className="relative">
      <button onClick={() => setOpen((v) => !v)} aria-haspopup="menu" aria-expanded={open}
        className="rounded border border-border px-2 py-0.5 text-xs hover:bg-surface-2">Pin</button>
      {open && (
        <div role="menu" className="absolute right-0 z-20 mt-1 w-60 rounded-lg border border-border bg-surface p-2 shadow-lg">
          <p className="px-1 pb-1 text-xs text-muted">Pin to dashboard</p>
          {list.isPending && <p className="px-1 py-1 text-xs text-muted">Loading…</p>}
          {list.data?.map((d) => (
            <button key={d.id} role="menuitem" onClick={() => pin.mutate(d.id)} disabled={pin.isPending}
              className="block w-full rounded px-2 py-1 text-left text-sm hover:bg-surface-2">
              {d.title} <span className="text-xs text-muted">· {d.tiles} chart{d.tiles === 1 ? "" : "s"}</span>
            </button>
          ))}
          <form className="mt-1 flex gap-1 border-t border-border pt-2" onSubmit={(e) => { e.preventDefault(); pin.mutate({ create: name }); }}>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} aria-label="New dashboard name"
              className="min-w-0 flex-1 rounded border border-border bg-bg px-2 py-1 text-sm" />
            <button disabled={pin.isPending} className="rounded bg-accent px-2 py-1 text-xs font-medium text-accent-fg disabled:opacity-50">New</button>
          </form>
          {pin.isError && <p role="alert" className="mt-1 px-1 text-xs text-danger">{friendly(pin.error)}</p>}
        </div>
      )}
    </span>
  );
}

