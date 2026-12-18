import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { createShare, listShares, revokeShare } from "../../lib/api";
import { friendly } from "../../lib/errors";

const fmtDate = (s: string) => new Date(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });

/** Read-only links to a frozen snapshot: the data as it is now and the dashboard as it looks now. */
export function ShareDialog({ dashboardId, onClose }: { dashboardId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [days, setDays] = useState(30);
  const [fresh, setFresh] = useState<{ url: string; expires: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const list = useQuery({ queryKey: ["shares", dashboardId], queryFn: () => listShares(dashboardId) });
  const create = useMutation({
    mutationFn: () => createShare(dashboardId, days),
    onSuccess: (r) => { setFresh({ url: `${window.location.origin}${r.path}`, expires: r.share.expires_at }); setCopied(false); void qc.invalidateQueries({ queryKey: ["shares", dashboardId] }); },
  });
  const revoke = useMutation({ mutationFn: revokeShare, onSuccess: () => { setFresh(null); void qc.invalidateQueries({ queryKey: ["shares", dashboardId] }); } });
  const copy = async () => { try { await navigator.clipboard.writeText(fresh!.url); setCopied(true); } catch { setCopied(false); } };

  return (
    <section aria-label="Share" className="space-y-3 rounded-xl border border-border bg-surface p-3 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">Share a read-only snapshot</h3>
        <button onClick={onClose} aria-label="Close sharing" className="text-muted hover:text-fg">✕</button>
      </div>
      <p className="text-muted">Anyone with the link can view this dashboard and use its filters, without signing in. They see the data and layout
        <em> as they are right now</em>; later edits don't change the link. You can revoke it any time.</p>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5">Expires in
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="rounded border border-border bg-bg px-1.5 py-1">
            {[1, 7, 30, 90].map((d) => <option key={d} value={d}>{d} day{d > 1 ? "s" : ""}</option>)}
          </select></label>
        <button onClick={() => create.mutate()} disabled={create.isPending}
          className="rounded-md bg-accent px-3 py-1.5 font-medium text-accent-fg disabled:opacity-50">{create.isPending ? "Creating…" : "Create link"}</button>
      </div>
      {create.isError && <p role="alert" className="text-danger">{friendly(create.error)}</p>}
      {fresh && (
        <div className="rounded-lg border border-accent/50 p-2">
          <div className="flex gap-2">
            <input readOnly value={fresh.url} aria-label="Share link" onFocus={(e) => e.currentTarget.select()}
              className="min-w-0 flex-1 rounded border border-border bg-bg px-2 py-1 font-mono text-xs" />
            <button onClick={copy} className="rounded border border-border px-2.5 py-1 hover:bg-surface-2">{copied ? "Copied" : "Copy"}</button>
          </div>
          <p className="mt-1 text-xs text-muted">Copy it now: for safety the link can't be shown again. Expires {fmtDate(fresh.expires)}.</p>
        </div>)}
      {list.data && list.data.length > 0 && (
        <ul className="divide-y divide-border" aria-label="Existing links">
          {list.data.map((s) => {
            const expired = new Date(s.expires_at) <= new Date();
            const dead = s.revoked || expired;
            return (
              <li key={s.id} className="flex items-center justify-between gap-2 py-1.5">
                <span className={dead ? "text-muted line-through" : ""}>Created {fmtDate(s.created_at)} · data v{s.dataset_version}</span>
                <span className="flex items-center gap-2 text-xs text-muted">
                  {s.revoked ? "Revoked" : expired ? "Expired" : `Expires ${fmtDate(s.expires_at)}`}
                  {!dead && <button onClick={() => revoke.mutate(s.id)} disabled={revoke.isPending} className="underline">Revoke</button>}
                </span>
              </li>);
          })}
        </ul>)}
    </section>
  );
}
