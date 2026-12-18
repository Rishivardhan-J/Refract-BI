import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listSamples, loadSample } from "../lib/api";
import { friendly } from "../lib/errors";
import { FALLBACK_SAMPLES } from "../lib/samples";
import { useApp } from "../lib/store";
import { SpinnerIcon } from "./Icons";

const POINTS = [
  ["Ask in plain words", "Type a question about your data. You get a chart, a number or a table, and the query behind it."],
  ["Every answer is checked", "Totals are re-derived a second way and badged Verified, Caveat or Unverified. If a question is unclear, Refract asks."],
  ["Clean, then keep it", "Fix messy columns with steps you approve, pin answers to a dashboard, filter it, and share a read-only link."],
];

/** The first screen: what Refract does, and one click to something real. */
export function Welcome() {
  const qc = useQueryClient();
  const setDataset = useApp((s) => s.setDataset);
  const setTour = useApp((s) => s.setTour);
  const list = useQuery({ queryKey: ["samples"], queryFn: listSamples, retry: false, staleTime: Infinity });
  const samples = list.data?.length ? list.data : FALLBACK_SAMPLES;
  const load = useMutation({
    mutationFn: ({ name }: { name: string; tour?: boolean }) => loadSample(name),
    onSuccess: (d, v) => { setDataset(d); setTour(!!v.tour); void qc.invalidateQueries({ queryKey: ["datasets"] }); },
  });
  const busy = load.isPending;
  const loadingName = load.isPending ? load.variables?.name : null;

  return (
    <div className="space-y-6 rounded-xl border border-border bg-surface p-5 sm:p-8">
      <div>
        <p className="text-2xl font-semibold sm:text-3xl">One question in. Every view out.</p>
        <p className="mt-2 max-w-2xl text-muted">Refract turns a spreadsheet into answers you can trust. Pick a sample to look around in a minute, or drop in your own CSV or Excel file.</p>
        <div className="mt-4 flex flex-wrap gap-2">
          <button disabled={busy} onClick={() => load.mutate({ name: "retail", tour: true })}
            className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-accent-fg disabled:opacity-50">
            {loadingName && load.variables?.tour ? "Loading…" : "Take the 60-second tour"}</button>
          <span className="self-center text-xs text-muted">Works offline in keyword mode, no account needed.</span>
        </div>
      </div>

      <ol className="grid gap-3 sm:grid-cols-3" aria-label="What Refract does">
        {POINTS.map(([t, d], i) => (
          <li key={t} className="rounded-lg bg-surface-2 p-3">
            <p className="text-sm font-semibold"><span className="mr-1.5 text-accent">{i + 1}</span>{t}</p>
            <p className="mt-1 text-xs text-muted">{d}</p>
          </li>))}
      </ol>

      <section aria-label="Sample data">
        <h2 className="text-sm font-semibold text-muted">START WITH SAMPLE DATA</h2>
        <ul className="mt-2 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {samples.map((s, i) => (
            <li key={s.name} className="flex flex-col rounded-lg border border-border p-3">
              <h3 className="text-sm font-semibold">{s.title}{i === 0 && <span className="ml-2 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-normal text-muted">Start here</span>}</h3>
              <p className="mt-1 text-xs text-muted">{s.description}</p>
              <p className="mt-1 flex-1 text-xs">{s.best_for}</p>
              <button disabled={busy} onClick={() => load.mutate({ name: s.name })} aria-label={`Use this sample: ${s.title}`}
                className="mt-2 flex items-center justify-center gap-1.5 self-start rounded-md border border-border px-3 py-1.5 text-sm hover:bg-surface-2 disabled:opacity-50">
                {loadingName === s.name && <SpinnerIcon />}{loadingName === s.name ? "Loading…" : "Use this sample"}</button>
            </li>))}
        </ul>
        {load.isError && <p role="alert" className="mt-2 text-sm text-danger">{friendly(load.error)}</p>}
      </section>
    </div>
  );
}
