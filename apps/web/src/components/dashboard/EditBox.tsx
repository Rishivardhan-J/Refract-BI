import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { chooseReading, editDashboard, startAsk, streamRun, undoDashboard, type Dashboard, type Dataset } from "../../lib/api";
import { applyEvent, type Turn } from "../../lib/store";
import { AnswerCard } from "../AnswerCard";

const IDEAS = ["make chart 1 a line", "only 2025", "add average amount by region", "rename the dashboard to Weekly review"];

interface Props { ds: Dataset; dash: Dashboard; onChanged: (d: Dashboard) => void }

/** Chat edits ("make chart 2 a line", "only 2025"). A reply that applied a change offers Undo; "add …" starts a normal
 *  ask (with refraction and verification) whose answer can be added to this dashboard. */
export function EditBox({ ds, dash, onChanged }: Props) {
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<{ text: string; kind: "ok" | "warn"; canUndo?: boolean } | null>(null);
  const [turn, setTurn] = useState<Turn | null>(null);
  const close = useRef<(() => void) | null>(null);
  useEffect(() => () => close.current?.(), []);

  const follow = (id: string, runId: string) => {
    close.current?.();
    close.current = streamRun(runId, (e) => setTurn((t) => (t ? { ...t, ...applyEvent(t, e) } : t)));
    setTurn((t) => (t ? { ...t, id, runId } : t));
  };
  const ask = async (question: string) => {
    const { run_id } = await startAsk(ds.id, question);
    setTurn({ id: run_id, runId: run_id, question, steps: [], status: "running" });
    follow(run_id, run_id);
  };

  const edit = useMutation({
    mutationFn: (instruction: string) => editDashboard(dash.id, instruction, dash.version),
    onSuccess: async (r) => {
      setText("");
      if (r.plan.kind === "patch" && r.dashboard) { onChanged(r.dashboard); setMsg({ text: r.plan.description, kind: "ok", canUndo: true }); setTurn(null); }
      else if (r.plan.kind === "ask" && r.plan.question) { setMsg({ text: r.plan.description, kind: "ok" }); await ask(r.plan.question).catch((e: Error) => setMsg({ text: e.message, kind: "warn" })); }
      else setMsg({ text: r.plan.description, kind: "warn" });
    },
    onError: (e: Error) => setMsg({ text: e.message, kind: "warn" }),
  });
  const undo = useMutation({ mutationFn: () => undoDashboard(dash.id), onSuccess: (d) => { onChanged(d); setMsg({ text: "Undone.", kind: "ok" }); } });

  const choose = async (i: number) => {
    if (!turn) return;
    const { run_id } = await chooseReading(turn.runId, i);
    setTurn({ ...turn, runId: run_id, status: "running", steps: [], refraction: undefined });
    follow(turn.id, run_id);
  };

  return (
    <section aria-label="Edit with chat" className="space-y-2">
      <form onSubmit={(e) => { e.preventDefault(); if (text.trim().length > 1) edit.mutate(text.trim()); }} className="flex gap-2">
        <input value={text} onChange={(e) => setText(e.target.value)} maxLength={400} aria-label="Edit this dashboard"
          placeholder="Edit this dashboard… e.g. “make chart 2 a line”, “only 2025”, “add revenue by region”"
          className="min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 py-2 text-sm" />
        <button disabled={edit.isPending} className="rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-surface-2 disabled:opacity-50">
          {edit.isPending ? "…" : "Edit"}</button>
      </form>
      {!msg && !turn && dash.spec.tiles.length > 0 && (
        <p className="text-xs text-muted">Try: {IDEAS.map((s, i) => (
          <span key={s}>{i > 0 && " · "}<button onClick={() => setText(s)} className="underline">{s}</button></span>))}</p>)}
      {msg && (
        <p role="status" className={`flex items-center gap-2 text-sm ${msg.kind === "warn" ? "text-danger" : "text-muted"}`}>
          <span>{msg.kind === "ok" ? "✓ " : ""}{msg.text}</span>
          {msg.canUndo && dash.can_undo && <button onClick={() => undo.mutate()} disabled={undo.isPending} className="underline">Undo</button>}
        </p>)}
      {turn && (
        <div className="space-y-1">
          <AnswerCard turn={turn} onChoose={(i) => void choose(i)} pinTo={dash.id} />
          <button onClick={() => { close.current?.(); setTurn(null); }} className="text-xs text-muted underline">Dismiss</button>
        </div>)}
    </section>
  );
}
