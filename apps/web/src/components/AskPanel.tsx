import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { chooseReading, getSuggestions, startAsk, startWhy, streamRun, type Answer, type Dataset } from "../lib/api";
import { applyEvent, useApp, type Turn } from "../lib/store";
import { followUps, suggestQuestions } from "../lib/suggest";
import { AnswerCard } from "./AnswerCard";
import { GuideStrip } from "./GuideStrip";
import { friendly } from "../lib/errors";

export function AskPanel({ ds }: { ds: Dataset }) {
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const { turns, addTurn, patchTurn } = useApp();
  const closers = useRef<(() => void)[]>([]);
  useEffect(() => () => closers.current.forEach((c) => c()), []);

  function follow(turnId: string, runId: string) {
    closers.current.push(streamRun(runId, (e) => patchTurn(turnId, (t) => applyEvent(t, e))));
  }

  async function ask(question: string) {
    const text = question.trim();
    if (text.length < 2) { setErr("Type a question of a few words, like “total amount by region”."); return; }
    setErr(null);
    setQ("");
    setStarting(true);
    try {
      const { run_id } = await startAsk(ds.id, text);
      addTurn({ id: run_id, runId: run_id, question: text, steps: [], status: "running" });
      follow(run_id, run_id);
    } catch (e) {
      setErr(friendly(e));
    } finally { setStarting(false); }
  }

  async function explain(a: Answer) {
    if (!a.ir) return;
    setErr(null);
    const m = ds.semantic.metrics.find((x) => x.name === a.ir!.metrics[0]);
    const question = `Why did ${(m?.label ?? "this").toLowerCase()} change?`;
    try {
      const { run_id } = await startWhy(ds.id, { question, ir: a.ir });
      addTurn({ id: run_id, runId: run_id, question, steps: [], status: "running" });
      follow(run_id, run_id);
    } catch (e) {
      setErr(friendly(e));
    }
  }

  async function choose(turn: Turn, index: number) {
    setErr(null);
    try {
      const { run_id } = await chooseReading(turn.runId, index);
      patchTurn(turn.id, { runId: run_id, status: "running", steps: [], refraction: undefined });
      follow(turn.id, run_id);
    } catch (e) {
      setErr(friendly(e));
    }
  }

  const sugg = useQuery({ queryKey: ["suggestions", ds.id, ds.version], queryFn: () => getSuggestions(ds.id), retry: false, staleTime: 60_000 });
  const chips = sugg.data?.length ? sugg.data : suggestQuestions(ds).map((question) => ({ question, kind: "headline" as const, reason: "" }));
  const newest = turns.find((t) => t.status === "done" && t.answer)?.id;

  return (
    <section aria-label="Ask a question" className="space-y-3">
      <GuideStrip ds={ds} onAsk={ask} />
      <form onSubmit={(e) => { e.preventDefault(); void ask(q); }} className="flex gap-2">
        <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} aria-label="Question"
          placeholder="Ask anything about your data…"
          className="min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 py-2 text-sm" />
        <button disabled={starting} className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-fg disabled:opacity-60">Ask</button>
      </form>
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {turns.length === 0 && (
        <div className="flex flex-wrap gap-2">
          {chips.map((s) => (
            <button key={s.question} onClick={() => ask(s.question)} title={s.reason || undefined}
              className={`rounded-full border px-3 py-1 text-sm hover:bg-surface-2 ${s.kind === "why" ? "border-accent text-accent" : "border-border"}`}>{s.question}</button>
          ))}
        </div>
      )}
      <div className="space-y-3">{turns.map((t) => (
        <AnswerCard key={t.id} turn={t} onChoose={(i) => choose(t, i)} onWhy={explain} onAsk={ask}
          followUps={t.id === newest && t.answer ? followUps(t.answer, ds) : []} />))}</div>
    </section>
  );
}
