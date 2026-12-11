import { useEffect, useRef, useState } from "react";
import { chooseReading, startAsk, streamRun, type Dataset } from "../lib/api";
import { applyEvent, useApp, type Turn } from "../lib/store";
import { suggestQuestions } from "../lib/suggest";
import { AnswerCard } from "./AnswerCard";

export function AskPanel({ ds }: { ds: Dataset }) {
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const { turns, addTurn, patchTurn } = useApp();
  const closers = useRef<(() => void)[]>([]);
  useEffect(() => () => closers.current.forEach((c) => c()), []);

  function follow(turnId: string, runId: string) {
    closers.current.push(streamRun(runId, (e) => patchTurn(turnId, (t) => applyEvent(t, e))));
  }

  async function ask(question: string) {
    const text = question.trim();
    if (text.length < 2) return;
    setErr(null);
    setQ("");
    try {
      const { run_id } = await startAsk(ds.id, text);
      addTurn({ id: run_id, runId: run_id, question: text, steps: [], status: "running" });
      follow(run_id, run_id);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  async function choose(turn: Turn, index: number) {
    setErr(null);
    try {
      const { run_id } = await chooseReading(turn.runId, index);
      patchTurn(turn.id, { runId: run_id, status: "running", steps: [], refraction: undefined });
      follow(turn.id, run_id);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <section aria-label="Ask a question" className="space-y-3">
      <form onSubmit={(e) => { e.preventDefault(); ask(q); }} className="flex gap-2">
        <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={500} aria-label="Question"
          placeholder="Ask anything about your data…"
          className="min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 py-2 text-sm" />
        <button className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-fg">Ask</button>
      </form>
      {err && <p role="alert" className="text-sm text-danger">{err}</p>}
      {turns.length === 0 && (
        <div className="flex flex-wrap gap-2">
          {suggestQuestions(ds).map((s) => (
            <button key={s} onClick={() => ask(s)}
              className="rounded-full border border-border px-3 py-1 text-sm hover:bg-surface-2">{s}</button>
          ))}
        </div>
      )}
      <div className="space-y-3">{turns.map((t) => <AnswerCard key={t.id} turn={t} onChoose={(i) => choose(t, i)} />)}</div>
    </section>
  );
}
