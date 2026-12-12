import { useState } from "react";
import type { Answer } from "../lib/api";
import type { Turn } from "../lib/store";
import { ChartBody, DataTable } from "./ChartBody";
import { FeedbackBar } from "./FeedbackBar";
import { PinMenu } from "./PinMenu";
import { RefractionView } from "./RefractionView";
import { WhyView } from "./WhyView";

const BADGE = {
  verified: ["Verified", "text-accent"],
  caveat: ["Caveat", "text-danger"],
  unverified: ["Unverified", "text-muted"],
} as const;

function Body({ a }: { a: Answer }) {
  return <ChartBody data={a} kpiClass="py-4 text-4xl" />;
}

/** `pinTo`: undefined = offer the pin menu, a dashboard id = pin straight to it, null = no pinning. */
export function AnswerCard({ turn, onChoose, pinTo, onWhy, onAsk, followUps = [] }: {
  turn: Turn; onChoose: (i: number) => void; pinTo?: string | null;
  onWhy?: (a: Answer) => void; onAsk?: (q: string) => void; followUps?: string[];
}) {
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
      {turn.why && <WhyView e={turn.why} runId={turn.runId} />}
      {turn.status === "clarify" && <p className="mt-2 text-sm">{turn.message}</p>}
      {turn.status === "error" && <p role="alert" className="mt-2 text-sm text-danger">{turn.message}</p>}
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
            {a.usage && a.usage.calls > 0 && <span title={`${a.usage.calls} AI call${a.usage.calls > 1 ? "s" : ""}, ${a.usage.tokens.toLocaleString()} tokens`}>AI ≈ ${a.usage.cost_usd < 0.0001 ? "<0.0001" : a.usage.cost_usd.toFixed(4)}</span>}
            {a.usage?.degraded && <span className="text-danger">AI budget reached: answered without the AI</span>}
            {!!a.repairs && <span>{a.repairs} auto-fix{a.repairs > 1 ? "es" : ""}</span>}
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
