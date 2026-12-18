import { useEffect, useState } from "react";
import type { Answer } from "../lib/api";
import type { Turn } from "../lib/store";
import { ChartBody, DataTable } from "./ChartBody";
import { FeedbackBar } from "./FeedbackBar";
import { InfoIcon, SpinnerIcon, StatusIcon, CheckIcon, AlertIcon } from "./Icons";
import { PinMenu } from "./PinMenu";
import { RefractionView } from "./RefractionView";
import { VerificationBadge } from "./VerificationBadge";
import { WhyView } from "./WhyView";

function Body({ a }: { a: Answer }) {
  return <ChartBody data={a} kpiClass="py-4 text-4xl" />;
}

/** Says "still working" once a run has taken a while, so a slow answer never looks like a frozen one. */
function Patience({ since }: { since: boolean }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!since) return;
    const t = setTimeout(() => setSlow(true), 4000);
    return () => clearTimeout(t);
  }, [since]);
  return slow ? <p className="mt-1 text-xs text-muted">Still working. Bigger files and AI calls can take a few seconds.</p> : null;
}

/** `pinTo`: undefined = offer the pin menu, a dashboard id = pin straight to it, null = no pinning. */
export function AnswerCard({ turn, onChoose, pinTo, onWhy, onAsk, followUps = [] }: {
  turn: Turn; onChoose: (i: number) => void; pinTo?: string | null;
  onWhy?: (a: Answer) => void; onAsk?: (q: string) => void; followUps?: string[];
}) {
  const [showSql, setShowSql] = useState(false);
  const [showData, setShowData] = useState(false);
  const a = turn.answer;
  const total = a ? Object.values(a.timings).reduce((x, y) => x + y, 0) : 0;
  return (
    <article className="rounded-xl border border-border bg-surface p-4" aria-busy={turn.status === "running"}>
      <h3 className="text-sm font-medium text-muted">“{turn.question}”</h3>
      {turn.status === "running" && (
        <>
          <ol className="mt-2 space-y-1 text-sm" role="status" aria-label="Progress">
            {turn.steps.length === 0 && <li className="flex items-center gap-1.5 text-muted"><SpinnerIcon />Starting</li>}
            {turn.steps.map((s, i) => (
              <li key={i} className={`flex items-center gap-1.5 ${s.status === "done" ? "text-muted" : ""}`}>
                {s.status === "done" ? <CheckIcon className="text-accent" /> : s.status === "warn" ? <AlertIcon className="text-warn" /> : <SpinnerIcon />}
                {s.label}
              </li>
            ))}
          </ol>
          <Patience since />
        </>
      )}
      {turn.status === "refract" && turn.refraction && (
        <RefractionView r={turn.refraction} busy={false} onChoose={onChoose} />
      )}
      {turn.why && <WhyView e={turn.why} runId={turn.runId} />}
      {turn.status === "clarify" && (
        <div className="mt-2 text-sm" role="status">
          <p className="flex items-start gap-1.5"><InfoIcon className="mt-0.5 text-muted" />
            <span>{turn.choices?.length ? turn.message?.replace(/\s*Available:.*$/s, "") : turn.message}</span></p>
          {onAsk && !!turn.choices?.length && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-label="Measures you can ask about">
              <span className="text-xs text-muted">Did you mean:</span>
              {turn.choices.map((c) => (
                <button key={c.name} onClick={() => onAsk(`What is the ${c.label.toLowerCase()}?`)}
                  className="rounded-full border border-border px-2.5 py-0.5 text-xs hover:bg-surface-2">{c.label}</button>))}
            </div>)}
        </div>)}
      {turn.status === "error" && <p role="alert" className="mt-2 flex items-start gap-1.5 text-sm text-danger"><AlertIcon className="mt-0.5" /><span>{turn.message}</span></p>}
      {a && (
        <>
          <div className="mt-1 flex items-center justify-between gap-2">
            <h4 className="font-semibold">{a.title}</h4>
            <div className="flex items-center gap-2">
              {a.custom_sql && <span className="rounded border border-border px-1.5 text-xs text-muted">Custom SQL</span>}
              {onWhy && a.ir && !a.custom_sql && (
                <button onClick={() => onWhy(a)} title="Explain what drove the latest change in this number"
                  className="rounded-md border border-border px-2 py-0.5 text-sm hover:bg-surface-2">Why?</button>)}
              {pinTo !== null && <PinMenu answer={a} fixedDashboard={pinTo ?? undefined} />}
              <VerificationBadge status={a.verification.status} reason={a.verification.reason} />
            </div>
          </div>
          <Body a={a} />
          <p className={`mt-1 text-xs ${a.verification.status === "unverified" ? "text-danger" : a.verification.status === "caveat" ? "text-warn" : "text-muted"}`}>
            {a.verification.reason}
          </p>
          {a.usage?.degraded && (
            <p className="mt-1 flex items-center gap-1.5 text-xs text-warn"><AlertIcon />The AI budget was reached, so this was answered with keyword matching.</p>)}
          <details className="mt-2 text-sm">
            <summary className="cursor-pointer text-muted">How this was calculated</summary>
            <ul className="mt-1 list-disc pl-5">
              {a.explanation.map((e, i) => <li key={i}>{e}</li>)}
              {a.assumptions.map((e, i) => <li key={`a${i}`} className="text-muted">Assumption: {e}</li>)}
            </ul>
            {a.verification.checks && (
              <ul className="mt-2 space-y-0.5 text-xs" aria-label="Verification checks">
                {a.verification.checks.map((c) => (
                  <li key={c.name} className={`flex items-start gap-1.5 ${c.status === "fail" ? "text-danger" : c.status === "warn" ? "text-warn" : "text-muted"}`}>
                    <span className="mt-0.5"><StatusIcon status={c.status} /></span><span>{c.detail}</span>
                  </li>
                ))}
              </ul>
            )}
          </details>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-muted">
            <button onClick={() => setShowSql((v) => !v)} className="underline">{showSql ? "Hide" : "View"} SQL</button>
            <button onClick={() => setShowData((v) => !v)} className="underline">{showData ? "Hide" : "View"} data</button>
            <span>{a.rows.length} row{a.rows.length === 1 ? "" : "s"}{a.truncated ? " (truncated)" : ""}</span>
            <span title="How this answer was produced">
              {[a.dataset_version !== undefined ? `data v${a.dataset_version}` : "", `${total.toFixed(0)} ms`,
                a.source === "rules" ? "keyword mode" : a.source,
                a.usage && a.usage.calls > 0 ? `AI ≈ $${a.usage.cost_usd < 0.0001 ? "<0.0001" : a.usage.cost_usd.toFixed(4)}` : "",
                a.repairs ? `${a.repairs} auto-fix${a.repairs > 1 ? "es" : ""}` : ""].filter(Boolean).join(" · ")}
            </span>
          </div>
          {showSql && <pre className="mt-2 overflow-auto rounded-md bg-surface-2 p-3 text-xs"><code>{a.sql}</code></pre>}
          {showData && a.chart.mark !== "table" && <div className="mt-2"><DataTable columns={a.columns} rows={a.rows} /></div>}
          <FeedbackBar runId={turn.runId} />
          {onAsk && followUps.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-label="Follow-up questions">
              <span className="text-xs text-muted">Next:</span>
              {followUps.map((q) => <button key={q} onClick={() => onAsk(q)}
                className="rounded-full border border-border px-2.5 py-0.5 text-xs hover:bg-surface-2">{q}</button>)}
            </div>)}
        </>
      )}
    </article>
  );
}
