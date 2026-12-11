import { lazy, Suspense, useState } from "react";
import type { Answer } from "../lib/api";
import type { Turn } from "../lib/store";
import { useTheme } from "../lib/theme";
import { fmt, toVegaLite } from "../lib/vega";
import { RefractionView } from "./RefractionView";

const VegaLite = lazy(() => import("react-vega").then((m) => ({ default: m.VegaLite })));

const BADGE = {
  verified: ["Verified", "text-accent"],
  caveat: ["Caveat", "text-danger"],
  unverified: ["Unverified", "text-muted"],
} as const;

function Body({ a }: { a: Answer }) {
  useTheme((s) => s.theme); // re-render (and re-theme the chart) when the theme flips
  if (a.chart.mark === "kpi" && a.rows[0]) {
    return <p className="py-4 text-4xl font-semibold text-accent">{fmt(a.rows[0][a.columns.indexOf(a.chart.y ?? a.columns[0])])}</p>;
  }
  const spec = toVegaLite(a);
  if (spec) return <div className="w-full min-h-[260px]"><Suspense fallback={<p className="text-sm text-muted">Loading chart…</p>}><VegaLite spec={spec as never} actions={false} style={{ width: "100%" }} /></Suspense></div>;
  return <DataTable a={a} />;
}

function DataTable({ a }: { a: Answer }) {
  return (
    <div className="max-h-72 overflow-auto">
      <table className="w-full text-left text-sm">
        <thead className="sticky top-0 bg-surface text-muted">
          <tr>{a.columns.map((c) => <th key={c} className="py-1 pr-3">{c}</th>)}</tr>
        </thead>
        <tbody>
          {a.rows.map((r, i) => (
            <tr key={i} className="border-t border-border">{r.map((v, j) => <td key={j} className="py-1 pr-3">{fmt(v)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function AnswerCard({ turn, onChoose }: { turn: Turn; onChoose: (i: number) => void }) {
  const [showSql, setShowSql] = useState(false);
  const [showData, setShowData] = useState(false);
  const a = turn.answer;
  return (
    <article className="rounded-xl border border-border bg-surface p-4" aria-busy={turn.status === "running"}>
      <h3 className="text-sm font-medium text-muted">“{turn.question}”</h3>
      {turn.status === "running" && (
        <ol className="mt-2 space-y-1 text-sm" role="status">
          {turn.steps.map((s, i) => (
            <li key={i} className={s.status === "done" ? "text-muted" : ""}>
              {s.status === "done" ? "✓" : s.status === "warn" ? "!" : "…"} {s.label}
            </li>
          ))}
        </ol>
      )}
      {turn.status === "refract" && turn.refraction && (
        <RefractionView r={turn.refraction} busy={false} onChoose={onChoose} />
      )}
      {turn.status === "clarify" && <p className="mt-2 text-sm">{turn.message}</p>}
      {turn.status === "error" && <p role="alert" className="mt-2 text-sm text-danger">{turn.message}</p>}
      {a && (
        <>
          <div className="mt-1 flex items-center justify-between gap-2">
            <h4 className="font-semibold">{a.title}</h4>
            <div className="flex items-center gap-2">
              {a.custom_sql && <span className="rounded border border-border px-1.5 text-xs text-muted">Custom SQL</span>}
              <span className={`text-xs ${BADGE[a.verification.status][1]}`} title={a.verification.reason}>
                {BADGE[a.verification.status][0]}
              </span>
            </div>
          </div>
          <Body a={a} />
          <p className={`mt-1 text-xs ${a.verification.status === "unverified" ? "text-danger" : "text-muted"}`}>
            {a.verification.reason}
          </p>
          <details className="mt-2 text-sm">
            <summary className="cursor-pointer text-muted">How this was calculated</summary>
            <ul className="mt-1 list-disc pl-5">
              {a.explanation.map((e, i) => <li key={i}>{e}</li>)}
              {a.assumptions.map((e, i) => <li key={`a${i}`} className="text-muted">Assumption: {e}</li>)}
            </ul>
            {a.verification.checks && (
              <ul className="mt-2 space-y-0.5 text-xs" aria-label="Verification checks">
                {a.verification.checks.map((c) => (
                  <li key={c.name} className={c.status === "fail" ? "text-danger" : "text-muted"}>
                    {{ pass: "✓", warn: "!", fail: "✗", skip: "–" }[c.status]} {c.detail}
                  </li>
                ))}
              </ul>
            )}
          </details>
          <div className="mt-2 flex flex-wrap gap-3 text-xs text-muted">
            <button onClick={() => setShowSql((v) => !v)} className="underline">{showSql ? "Hide" : "View"} SQL</button>
            <button onClick={() => setShowData((v) => !v)} className="underline">{showData ? "Hide" : "View"} data</button>
            <span>{a.rows.length} rows{a.truncated ? " (truncated)" : ""}</span>
            {a.dataset_version !== undefined && <span title="The version of your data this answer was computed on">data v{a.dataset_version}</span>}
            <span>{Object.values(a.timings).reduce((x, y) => x + y, 0).toFixed(0)} ms</span>
            <span>{a.source === "rules" ? "keyword matching" : a.source}</span>
            {!!a.repairs && <span>{a.repairs} auto-fix{a.repairs > 1 ? "es" : ""}</span>}
          </div>
          {showSql && <pre className="mt-2 overflow-auto rounded-md bg-surface-2 p-3 text-xs"><code>{a.sql}</code></pre>}
          {showData && a.chart.mark !== "table" && <div className="mt-2"><DataTable a={a} /></div>}
        </>
      )}
    </article>
  );
}
