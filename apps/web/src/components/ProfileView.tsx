import type { Dataset } from "../lib/api";
import { fmt } from "../lib/vega";

export function ProfileView({ ds }: { ds: Dataset }) {
  const { profile, semantic } = ds;
  return (
    <section aria-label="Dataset profile" className="rounded-xl border border-border bg-surface p-4">
      <h2 className="text-sm font-semibold text-muted">PROFILE</h2>
      <p className="mt-1 text-sm">
        <span className="font-medium">{ds.name}</span> <span className="text-muted">v{ds.version}</span> · {profile.row_count.toLocaleString()} rows ·{" "}
        {profile.columns.length} columns
        {profile.duplicate_rows > 0 && <span className="text-danger"> · {profile.duplicate_rows} duplicate rows</span>}
      </p>
      <div className="mt-3 max-h-64 overflow-auto">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 bg-surface text-muted">
            <tr><th className="py-1 pr-2">Column</th><th className="pr-2">Type</th><th className="pr-2">Nulls</th><th>Distinct</th></tr>
          </thead>
          <tbody>
            {profile.columns.map((c) => (
              <tr key={c.name} className="border-t border-border">
                <td className="py-1 pr-2 font-medium">{c.name}</td>
                <td className="pr-2 text-muted">{c.kind}{c.suggestion ? ` · looks like ${c.suggestion.replace("_", " ")}` : ""}</td>
                <td className="pr-2">{fmt(c.null_count)}</td>
                <td>{fmt(c.distinct_count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3 className="mt-3 text-xs font-semibold text-muted">METRICS REFRACT UNDERSTANDS</h3>
      <div className="mt-1 flex flex-wrap gap-1">
        {semantic.metrics.map((m) => (
          <span key={m.name} className="rounded-full bg-surface-2 px-2 py-0.5 text-xs">{m.label}</span>
        ))}
      </div>
    </section>
  );
}
