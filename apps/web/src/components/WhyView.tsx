import { useState } from "react";
import type { WhyEvent, WhyResult } from "../lib/api";
import { contributionRows, headline, num, pct, signed } from "../lib/why";
import { ChartBody } from "./ChartBody";
import { FeedbackBar } from "./FeedbackBar";
import { StatusIcon } from "./Icons";
import { VerificationBadge } from "./VerificationBadge";

/** The answer to "why did X change?": the claim, who drove it, and the query behind every sentence. */
export function WhyView({ e, runId, showFeedback = true }: { e: WhyEvent; runId?: string; showFeedback?: boolean }) {
  const r: WhyResult = e.result;
  const [open, setOpen] = useState<string | null>(null);
  const [asTable, setAsTable] = useState(false);
  const claims = new Map(r.claims.map((c) => [c.id, c]));
  const chart = contributionRows(r);
  const tone = r.direction === "down" ? "text-danger" : r.direction === "up" ? "text-accent" : "text-muted";
  const cites = [...new Set(r.narration.flatMap((n) => n.claims))];
  return (
    <div className="mt-1 space-y-3" data-testid="why">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h4 className="font-semibold">{headline(r)}</h4>
          <p className={`text-3xl font-semibold ${tone}`} aria-label={`Change: ${signed(r.delta)}`}>
            {signed(r.delta)} <span className="text-base font-normal text-muted">{r.pct != null ? `(${pct(r.pct, true)})` : ""}</span></p>
          <p className="text-xs text-muted">{num(r.before)} in {r.previous.label} → {num(r.after)} in {r.current.label}</p>
        </div>
        <span className="shrink-0"><VerificationBadge status={r.verdict.status} reason={r.verdict.reason} /></span>
      </div>

      <ol className="space-y-1.5 text-sm" aria-label="What happened">
        {r.narration.map((n, i) => (
          <li key={i}>{n.text}{" "}
            {n.claims.map((id) => (
              <button key={id} onClick={() => setOpen(open === id ? null : id)} aria-expanded={open === id}
                aria-label={`${cites.indexOf(id) + 1}. Show the query behind: ${n.text.slice(0, 40)}`} title="Show the query behind this"
                className={`ml-0.5 rounded border px-1 text-[11px] align-middle ${open === id ? "border-accent text-accent" : "border-border text-muted hover:bg-surface-2"}`}>
                {cites.indexOf(id) + 1}</button>))}
          </li>))}
      </ol>
      {open && claims.get(open) && (
        <div className="rounded-md border border-border bg-surface-2 p-2 text-xs" role="region" aria-label="Query behind this claim">
          <p className="mb-1">{claims.get(open)!.summary}</p>
          {claims.get(open)!.queries.map((q) => (
            <details key={q.label} className="mt-1"><summary className="cursor-pointer text-muted">{q.label}</summary>
              <pre className="mt-1 overflow-auto"><code>{q.sql}</code></pre></details>))}
        </div>)}
      {r.narration_source !== "template" && <p className="text-xs text-muted">Wording by {r.narration_source}; every number is checked against the computed claims.</p>}

      {chart.rows.length > 1 && (
        <div>
          <div className="flex items-center justify-between">
            <h5 className="text-xs font-semibold text-muted">CHANGE BY {chart.label.toUpperCase()}</h5>
            <button onClick={() => setAsTable((x) => !x)} className="text-xs text-muted underline">{asTable ? "Chart" : "Data"}</button>
          </div>
          {asTable ? <SegTable r={r} dimension={r.drivers[0]?.dimension ?? r.tables[0]?.dimension} />
            : <ChartBody data={{ chart: { mark: "bar", x: "segment", y: "change", color: "direction" }, columns: chart.columns, rows: chart.rows }} height={170}
                label={`Change in ${r.metric_label.toLowerCase()} by ${chart.label}`} />}
        </div>)}

      {r.tables.length > 0 && (
        <details className="text-sm"><summary className="cursor-pointer text-muted">All breakdowns ({r.tables.length})</summary>
          <div className="mt-2 space-y-3">{r.tables.map((t) => (
            <div key={t.dimension}><h5 className="text-xs font-semibold text-muted">{t.label.toUpperCase()}</h5><SegTable r={r} dimension={t.dimension} /></div>))}
          </div>
        </details>)}

      <ul className="space-y-0.5 text-xs text-muted" aria-label="Checks and notes">
        {r.verdict.checks?.map((c) => <li key={c.name} className={`flex items-start gap-1.5 ${c.status === "fail" ? "text-danger" : c.status === "warn" ? "text-warn" : ""}`}><span className="mt-0.5"><StatusIcon status={c.status} /></span><span>{c.detail}</span></li>)}
        {r.notes.map((n) => <li key={n}>Note: {n}</li>)}
        {r.assumptions.map((n) => <li key={n}>Assumption: {n}</li>)}
        {r.filters_note && <li>{r.filters_note}</li>}
      </ul>
      {showFeedback && runId && <FeedbackBar runId={runId} />}
    </div>
  );
}

function SegTable({ r, dimension }: { r: WhyResult; dimension: string }) {
  const t = r.tables.find((x) => x.dimension === dimension);
  if (!t) return null;
  const avg = r.agg === "avg";
  return (
    <div className="max-h-64 overflow-auto">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-surface text-muted"><tr>
          <th className="py-1 pr-3">{t.label}</th><th className="pr-3 text-right">{r.previous.label}</th><th className="pr-3 text-right">{r.current.label}</th>
          <th className="pr-3 text-right">Change</th>{r.additive || avg ? <th className="pr-3 text-right">Share of change</th> : null}
          {avg ? <><th className="pr-3 text-right">Mix</th><th className="text-right">Rate</th></> : null}</tr></thead>
        <tbody>{t.segments.map((s) => (
          <tr key={s.value} className="border-t border-border">
            <td className="py-1 pr-3">{s.value}</td><td className="pr-3 text-right">{num(s.before)}</td><td className="pr-3 text-right">{num(s.after)}</td>
            <td className="pr-3 text-right">{signed(s.after - s.before)}</td>
            {r.additive || avg ? <td className="pr-3 text-right">{pct(s.share)}</td> : null}
            {avg ? <><td className="pr-3 text-right">{s.mix != null ? signed(s.mix) : "—"}</td><td className="text-right">{s.rate != null ? signed(s.rate) : "—"}</td></> : null}
          </tr>))}</tbody>
      </table>
    </div>
  );
}

