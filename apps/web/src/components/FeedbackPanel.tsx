import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { exportFeedback, listFeedback, triageFeedback, type Dataset, type Expected, type Feedback } from "../lib/api";
import { ThumbIcon } from "./ThumbIcon";
import { REASONS } from "./FeedbackBar";
import { friendly } from "../lib/errors";

const LABEL = Object.fromEntries(REASONS);
type Filter = "all" | Feedback["triage"];

function save(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url; a.download = name; a.click();
  URL.revokeObjectURL(url);
}

/** Feedback inbox: triage thumbs feedback into eval candidates. Nothing reaches the eval set without a person accepting it. */
export function FeedbackPanel({ ds }: { ds: Dataset }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [err, setErr] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["feedback-list", ds.id], queryFn: () => listFeedback(ds.id) });
  const rows = (q.data ?? []).filter((f) => filter === "all" || f.triage === filter);
  const n = (k: string) => (q.data ?? []).filter((f) => f.triage === k).length;

  async function exportAll() {
    setErr(null);
    try {
      const items = await exportFeedback(ds.id);
      if (!items.length) { setErr("Nothing to export yet: accept at least one answer with the right behaviour."); return; }
      save(`eval_candidates_${ds.name}.json`, items);
    } catch (e) { setErr(friendly(e)); }
  }

  return (
    <section aria-label="Feedback" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label="Filter feedback" className="flex gap-1 text-sm">
          {(["all", "new", "accepted", "rejected"] as Filter[]).map((f) => (
            <button key={f} aria-pressed={filter === f} onClick={() => setFilter(f)}
              className={`rounded-full border px-3 py-0.5 capitalize ${filter === f ? "border-accent bg-surface-2" : "border-border text-muted"}`}>
              {f}{f !== "all" && ` ${n(f)}`}</button>))}
        </div>
        <button onClick={() => void exportAll()} className="rounded-md border border-border px-3 py-1 text-sm hover:bg-surface-2">Export accepted for evals</button>
      </div>
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {q.isPending && <p role="status" className="text-sm text-muted">Loading…</p>}
      {q.data && rows.length === 0 && (
        <p className="rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted">
          {q.data.length === 0 ? "No feedback yet. Use the thumbs under an answer; it lands here." : "Nothing in this filter."}</p>)}
      <ul className="space-y-3">{rows.map((f) => <Item key={f.id} f={f} onError={setErr} />)}</ul>
    </section>
  );
}

function Item({ f, onError }: { f: Feedback; onError: (m: string | null) => void }) {
  const qc = useQueryClient();
  const snap = f.snapshot as { sql?: string; outcome?: string; message?: string; narration?: string[]; verification?: { status?: string } };
  const [kind, setKind] = useState<Expected["kind"]>(f.expected?.kind ?? "sql");
  const [sql, setSql] = useState(f.expected?.sql ?? (f.verdict === "up" ? snap.sql ?? "" : ""));
  const [readings, setReadings] = useState((f.expected?.readings ?? []).join("\n---\n"));
  const [busy, setBusy] = useState(false);

  async function run(body: Parameters<typeof triageFeedback>[1]) {
    setBusy(true); onError(null);
    try { await triageFeedback(f.id, body); await qc.invalidateQueries({ queryKey: ["feedback-list"] }); }
    catch (e) { onError(friendly(e)); }
    finally { setBusy(false); }
  }
  const expected = (): Expected => kind === "sql" ? { kind, sql }
    : kind === "ambiguous" ? { kind, readings: readings.split(/\n-{3,}\n/).map((x) => x.trim()).filter(Boolean) } : { kind };

  return (
    <li className="rounded-xl border border-border bg-surface p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="min-w-0"><span role="img" aria-label={f.verdict === "up" ? "Thumbs up" : "Thumbs down"} className={`inline-block align-text-bottom ${f.verdict === "up" ? "text-accent" : "text-danger"}`}><ThumbIcon dir={f.verdict} filled /></span>{" "}
          <span className="font-medium">“{f.question}”</span>{" "}
          <span className="text-xs text-muted">{f.kind === "why" ? "Why?" : "answer"} · data v{f.dataset_version}</span></p>
        <span className={`rounded-full border px-2 text-xs capitalize ${f.triage === "accepted" ? "border-accent text-accent" : "border-border text-muted"}`}>{f.triage}</span>
      </div>
      {(f.reasons.length > 0 || f.comment) && (
        <p className="mt-1 text-muted">{f.reasons.map((r) => LABEL[r] ?? r).join(" · ")}{f.comment && <><br />“{f.comment}”</>}</p>)}
      <details className="mt-1 text-xs"><summary className="cursor-pointer text-muted">What they saw</summary>
        {snap.sql && <pre className="mt-1 overflow-auto rounded bg-surface-2 p-2"><code>{snap.sql}</code></pre>}
        {snap.narration && <ul className="mt-1 list-disc pl-5">{snap.narration.map((t) => <li key={t}>{t}</li>)}</ul>}
        {snap.outcome && snap.outcome !== "answer" && snap.outcome !== "why" && <p className="mt-1">Outcome: {snap.outcome}{snap.message ? ` — ${snap.message}` : ""}</p>}
        {snap.verification?.status && <p className="mt-1">Verification: {snap.verification.status}</p>}
      </details>
      {f.kind === "answer" && (
        <div className="mt-2 space-y-2">
          <label className="flex items-center gap-2 text-xs text-muted">Right behaviour
            <select value={kind} onChange={(e) => setKind(e.target.value as Expected["kind"])} aria-label="Right behaviour"
              className="rounded-md border border-border bg-surface px-2 py-1 text-sm text-inherit">
              <option value="sql">Answer with this SQL</option><option value="ambiguous">Ask: it has several readings</option>
              <option value="unanswerable">Decline: the data can't answer it</option></select></label>
          {kind === "sql" && <textarea value={sql} onChange={(e) => setSql(e.target.value)} rows={3} aria-label="Correct SQL" spellCheck={false}
            placeholder={`SELECT … FROM ${(f.snapshot as { table?: string }).table ?? "the dataset table"}`}
            className="w-full rounded-md border border-border bg-surface px-2 py-1 font-mono text-xs" />}
          {kind === "ambiguous" && <textarea value={readings} onChange={(e) => setReadings(e.target.value)} rows={4} aria-label="Readings"
            placeholder={"One SQL query per reading, separated by a line with ---"}
            className="w-full rounded-md border border-border bg-surface px-2 py-1 font-mono text-xs" />}
        </div>)}
      <div className="mt-2 flex gap-2">
        {f.kind === "answer" && <button disabled={busy} onClick={() => void run({ expected: expected(), triage: "accepted" })}
          className="rounded-md bg-accent px-3 py-1 text-xs font-medium text-accent-fg disabled:opacity-50">Accept as eval case</button>}
        {f.triage !== "rejected" && <button disabled={busy} onClick={() => void run({ triage: "rejected" })} className="rounded-md border border-border px-3 py-1 text-xs hover:bg-surface-2">Dismiss</button>}
        {f.triage !== "new" && <button disabled={busy} onClick={() => void run({ triage: "new" })} className="text-xs underline">Reopen</button>}
      </div>
    </li>
  );
}
