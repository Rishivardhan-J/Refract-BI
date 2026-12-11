import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getChanges, markChangesSeen, type Changes, type Dashboard } from "../../lib/api";
import { fmt } from "../../lib/vega";

const pct = (a: number | null, b: number | null) =>
  a && b !== null && a !== 0 ? ` (${b >= a ? "+" : ""}${(((b - a) / Math.abs(a)) * 100).toFixed(1)}%)` : "";

export function ChangesView({ c, onDismiss, busy }: { c: Changes; onDismiss: () => void; busy?: boolean }) {
  const refresh = c.entries.filter((e) => e.kind === "refresh").at(-1);
  const warns = refresh?.report?.checks.filter((k) => k.status !== "pass") ?? [];
  return (
    <section role="status" aria-label="What changed" className="rounded-xl border border-accent/50 bg-surface p-3 text-sm">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="font-medium">{c.reverted ? "Your data went back to an earlier version" : "Your data changed since you last looked"}
            <span className="ml-2 text-xs font-normal text-muted">v{c.from_version} → v{c.to_version}</span></p>
          <ul className="mt-1 list-disc pl-5 text-muted">
            {c.entries.map((e) => <li key={e.version}>{e.description}{refresh && e.version === refresh.version && e.report
              ? ` — ${e.report.rows_before.toLocaleString()} → ${e.report.rows_after.toLocaleString()} rows` : ""}</li>)}
            {warns.map((w) => <li key={w.name} className="text-danger">{w.detail}</li>)}
          </ul>
        </div>
        <button onClick={onDismiss} disabled={busy} className="shrink-0 rounded-md border border-border px-2.5 py-1 hover:bg-surface-2 disabled:opacity-50">Got it</button>
      </div>
      {c.tiles.length > 0 ? (
        <ul className="mt-2 grid gap-1 sm:grid-cols-2" aria-label="Chart changes">
          {c.tiles.map((t) => (
            <li key={t.tile_id} className="rounded-md bg-surface-2 px-2 py-1">
              <span className="font-medium">{t.title}</span>:{" "}
              {t.before !== null && t.after !== null
                ? <>{fmt(t.before)} → <strong>{fmt(t.after)}</strong>{pct(t.before, t.after)}{t.kind === "total" ? " in total" : ""}</>
                : <>{t.rows_before} → {t.rows_after} rows</>}
            </li>))}
        </ul>) : <p className="mt-2 text-muted">No chart's numbers changed.</p>}
    </section>
  );
}

/** Shown on a dashboard when the dataset's version moved past the one the user last acknowledged. */
export function ChangesBanner({ dash, dataVersion }: { dash: Dashboard; dataVersion: number }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["changes", dash.id, dataVersion, dash.seen_dataset_version, dash.version], queryFn: () => getChanges(dash.id) });
  const seen = useMutation({
    mutationFn: () => markChangesSeen(dash.id),
    onSuccess: (d) => { qc.setQueryData(["dashboard", d.id], d); void qc.invalidateQueries({ queryKey: ["changes", dash.id] }); },
  });
  if (!q.data?.changed) return null;
  return <ChangesView c={q.data} onDismiss={() => seen.mutate()} busy={seen.isPending} />;
}
