import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { openShare, queryShare, shareFieldValues, type CrossFilter, type FilterValues } from "../lib/api";
import { activeValues, contentKey, initialValues, toggleCross, type Kinds } from "../lib/dash";
import { Canvas } from "./dashboard/Canvas";
import { FilterBar } from "./dashboard/FilterBar";
import { ThemeToggle } from "./ThemeToggle";
import { friendly } from "../lib/errors";

/** /s/:token: the one page that needs no account. Read-only, on a frozen snapshot of the data and the dashboard. */
export function SharePage({ token }: { token: string }) {
  const info = useQuery({ queryKey: ["share", token], queryFn: () => openShare(token), retry: false });
  const [cross, setCross] = useState<CrossFilter | null>(null);
  const [values, setValues] = useState<FilterValues | null>(null);
  const spec = info.data?.spec;
  const cur = values ?? (spec ? initialValues(spec) : {});
  const kinds: Kinds = useMemo(() => Object.fromEntries((info.data?.dimensions ?? []).map((d) => [d.name, d.kind])), [info.data]);
  const res = useQuery({
    queryKey: ["share-results", token, JSON.stringify(spec && activeValues(spec, cur)), JSON.stringify(cross)],
    queryFn: () => queryShare(token, activeValues(spec!, cur), cross ? [cross] : []),
    enabled: !!spec, placeholderData: keepPreviousData, retry: false,
  });

  return (
    <div className="mx-auto flex min-h-full max-w-6xl flex-col gap-4 px-4 py-6">
      <a href="#main" className="skip-link">Skip to content</a>
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Refract <span className="text-accent">BI</span></h1>
        <ThemeToggle />
      </header>
      <main id="main" tabIndex={-1} className="outline-none">
      {info.isPending && <p role="status" className="text-muted">Loading dashboard…</p>}
      {info.isError && (
        <div role="alert" className="rounded-xl border border-dashed border-border p-10 text-center">
          <p className="text-lg font-semibold">This link isn't available</p>
          <p className="mt-1 text-sm text-muted">It may have expired or been revoked by its owner. Ask them for a new one.</p>
        </div>)}
      {info.data && spec && (
        <div className="space-y-3">
          <div>
            <h2 className="text-2xl font-semibold">{info.data.title}</h2>
            <p className="text-xs text-muted">Read-only snapshot of “{info.data.dataset_name}” (data v{info.data.data_version}) · link expires {new Date(info.data.expires_at).toLocaleDateString()}</p>
          </div>
          <FilterBar spec={spec} kinds={kinds} values={cur} onValues={setValues} scope={`share:${token}`} version={info.data.data_version}
            fetchValues={(f) => shareFieldValues(token, f)} />
          {cross && (
            <p className="flex items-center gap-2 text-sm" role="status">
              <span className="rounded-full bg-surface-2 px-2.5 py-0.5">{cross.field.replace(/_/g, " ")}: <strong>{String(cross.values[0])}</strong></span>
              <button onClick={() => setCross(null)} className="text-xs underline text-muted">Clear</button></p>)}
          <Canvas key={contentKey(spec)} spec={spec} results={res.data?.tiles} loading={res.isPending} kinds={kinds} editable={false}
            cross={cross} onCross={(t, f, v) => setCross((c) => toggleCross(c, t, f, v))} selected={null} />
          {res.isError && <p role="alert" className="text-sm text-danger">{friendly(res.error)}</p>}
        </div>)}
      </main>
    </div>
  );
}
