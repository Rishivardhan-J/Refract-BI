import { lazy, Suspense } from "react";
import type { Refraction, RefractOption } from "../lib/api";
import { fmt, toVegaLite } from "../lib/vega";

const VegaLite = lazy(() => import("react-vega").then((m) => ({ default: m.VegaLite })));

function Preview({ o }: { o: RefractOption }) {
  const first = o.rows[0];
  if (o.chart.mark === "kpi" && first)
    return <p className="py-6 text-3xl font-semibold text-accent">{fmt(first[o.columns.indexOf(o.chart.y ?? o.columns[0])])}</p>;
  const spec = toVegaLite(o, 140);
  if (spec)
    return (
      <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
        <VegaLite spec={spec as never} actions={false} style={{ width: "100%" }} />
      </Suspense>
    );
  return (
    <table className="w-full text-left text-xs">
      <tbody>
        {o.rows.slice(0, 5).map((r, i) => (
          <tr key={i} className="border-t border-border">{r.map((v, j) => <td key={j} className="py-1 pr-2">{fmt(v)}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

/** Refraction: one question, several readings side by side. The user picks one; it's remembered. */
export function RefractionView({ r, busy, onChoose }: { r: Refraction; busy: boolean; onChoose: (i: number) => void }) {
  return (
    <div className="mt-2" role="group" aria-label="Choose an interpretation">
      <p className="text-sm">
        {r.term ? <>“<strong>{r.term}</strong>” can mean more than one thing.</> : "This can mean more than one thing."}{" "}
        <span className="text-muted">Pick the one you meant; I’ll remember it.</span>
      </p>
      <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {r.options.map((o, i) => (
          <div key={i} className="flex flex-col rounded-lg border border-border bg-surface-2 p-3">
            <h4 className="text-sm font-semibold">{o.label}</h4>
            <div className="min-h-[96px] flex-1"><Preview o={o} /></div>
            <ul className="mt-1 list-disc pl-4 text-xs text-muted">
              {o.explanation.slice(0, 2).map((e, k) => <li key={k}>{e}</li>)}
            </ul>
            <button disabled={busy} onClick={() => onChoose(i)}
              className="mt-2 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-accent-fg disabled:opacity-50">
              Use this
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
