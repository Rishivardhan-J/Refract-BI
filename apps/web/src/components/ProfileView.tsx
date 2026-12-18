import { useMutation } from "@tanstack/react-query";
import { setPrivacy, type Dataset } from "../lib/api";
import { useApp } from "../lib/store";
import { fmt } from "../lib/vega";
import { friendly } from "../lib/errors";

export function ProfileView({ ds }: { ds: Dataset }) {
  const { profile, semantic } = ds;
  const update = useApp((s) => s.updateDataset);
  const toggle = useMutation({ mutationFn: ({ column, share }: { column: string; share: boolean }) => setPrivacy(ds.id, column, share), onSuccess: update });
  // the same rule as the server's hidden_columns: hidden if the owner said so, or it looks personal and they haven't opted in
  const hidden = new Set(profile.columns.filter((c) => ds.privacy?.[c.name] === false || (c.pii && ds.privacy?.[c.name] !== true)).map((c) => c.name));
  const personal = profile.columns.filter((c) => c.pii || ds.privacy?.[c.name] === false);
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
                <td className="py-1 pr-2 font-medium">{c.name}
                  {c.pii && <span className="ml-1 rounded bg-surface-2 px-1 text-[10px] font-normal text-danger" title={`Looks like personal data (${c.pii.replace("_", " ")})`}>personal</span>}</td>
                <td className="pr-2 text-muted">{c.kind}{c.suggestion ? ` · looks like ${c.suggestion.replace("_", " ")}` : ""}</td>
                <td className="pr-2">{fmt(c.null_count)}</td>
                <td>{fmt(c.distinct_count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {personal.length > 0 && (
        <div className="mt-3 rounded-lg border border-border p-2.5" role="group" aria-label="Personal data">
          <h3 className="text-xs font-semibold text-muted">PERSONAL DATA</h3>
          <p className="mt-1 text-xs text-muted">These columns look personal. Their example values are never sent to the AI unless you allow it.
            Totals, charts and filters on these columns work as usual.</p>
          <ul className="mt-1.5 space-y-1">
            {personal.map((c) => (
              <li key={c.name} className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium">{c.name}</span>
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={!hidden.has(c.name)} disabled={toggle.isPending}
                    onChange={(e) => toggle.mutate({ column: c.name, share: e.target.checked })} />
                  Send examples to the AI
                </label>
              </li>))}
          </ul>
          {toggle.isError && <p role="alert" className="mt-1 text-xs text-danger">{friendly(toggle.error)}</p>}
        </div>)}
      <h3 className="mt-3 text-xs font-semibold text-muted">METRICS REFRACT UNDERSTANDS</h3>
      <div className="mt-1 flex flex-wrap gap-1">
        {semantic.metrics.map((m) => (
          <span key={m.name} className="rounded-full bg-surface-2 px-2 py-0.5 text-xs">{m.label}</span>
        ))}
      </div>
    </section>
  );
}
