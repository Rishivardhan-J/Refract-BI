import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ThumbIcon } from "./ThumbIcon";
import { getFeedback, putFeedback, type Feedback, type FeedbackReason } from "../lib/api";
import { friendly } from "../lib/errors";

export const REASONS: [FeedbackReason, string][] = [
  ["wrong_number", "The number is wrong"], ["misunderstood", "Misunderstood my question"], ["wrong_chart", "Wrong kind of chart"],
  ["missing_data", "Something is missing"], ["slow", "Too slow"], ["other", "Something else"],
];

/** Thumbs up / down on a finished run. A thumbs-down asks what was wrong (optional) and stores the answer for triage into the evals. */
export function FeedbackBar({ runId }: { runId: string }) {
  const qc = useQueryClient();
  const key = ["feedback", runId];
  const saved = useQuery({ queryKey: key, queryFn: () => getFeedback(runId), retry: false });
  const [open, setOpen] = useState(false);
  const [reasons, setReasons] = useState<FeedbackReason[]>([]);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const fb = saved.data;

  async function send(verdict: "up" | "down", withDetails = false) {
    setBusy(true); setErr(null);
    try {
      const out: Feedback = await putFeedback(runId, verdict === "up" ? { verdict } : { verdict, reasons: withDetails ? reasons : [], comment: withDetails ? comment : "" });
      qc.setQueryData(key, out);
      void qc.invalidateQueries({ queryKey: ["feedback-list"] });
      setOpen(verdict === "down" && !withDetails);
    } catch (e) { setErr(friendly(e)); } finally { setBusy(false); }
  }
  const btn = (on: boolean, bad = false) => `inline-flex items-center rounded-md border px-2 py-1 text-sm transition-colors ${on ? `bg-surface-2 ${bad ? "border-danger text-danger" : "border-accent text-accent"}` : "border-border text-muted hover:bg-surface-2"}`;
  return (
    <div className="mt-2 border-t border-border pt-2 text-sm" aria-label="Feedback">
      <div className="flex items-center gap-2">
        <span className="text-xs text-muted">Was this right?</span>
        <button disabled={busy} aria-pressed={fb?.verdict === "up"} aria-label="Good answer" onClick={() => void send("up")} className={btn(fb?.verdict === "up")}><ThumbIcon dir="up" filled={fb?.verdict === "up"} /></button>
        <button disabled={busy} aria-pressed={fb?.verdict === "down"} aria-label="Wrong or unhelpful" onClick={() => void send("down")} className={btn(fb?.verdict === "down", true)}><ThumbIcon dir="down" filled={fb?.verdict === "down"} /></button>
        {fb && !open && <span role="status" className="text-xs text-muted">{fb.verdict === "up" ? "Thanks, noted." : "Noted. Tell us what was wrong?"}</span>}
        {fb?.verdict === "down" && !open && <button className="text-xs underline" onClick={() => { setReasons(fb.reasons); setComment(fb.comment); setOpen(true); }}>
          {fb.reasons.length || fb.comment ? "Edit details" : "Add details"}</button>}
      </div>
      {open && fb?.verdict === "down" && (
        <form className="mt-2 space-y-2" onSubmit={(e) => { e.preventDefault(); void send("down", true); }}>
          <fieldset className="flex flex-wrap gap-1.5">
            <legend className="sr-only">What was wrong?</legend>
            {REASONS.map(([r, label]) => (
              <label key={r} className={`cursor-pointer rounded-full border px-2.5 py-0.5 text-xs ${reasons.includes(r) ? "border-accent bg-surface-2" : "border-border text-muted"}`}>
                <input type="checkbox" className="sr-only" checked={reasons.includes(r)}
                  onChange={() => setReasons((cur) => (cur.includes(r) ? cur.filter((x) => x !== r) : [...cur, r]))} />
                {label}
              </label>))}
          </fieldset>
          <textarea value={comment} onChange={(e) => setComment(e.target.value)} maxLength={1000} rows={2} aria-label="What's wrong?"
            placeholder="What's wrong? What did you expect to see? (optional)"
            className="w-full rounded-md border border-border bg-surface px-2 py-1 text-sm" />
          <div className="flex gap-2">
            <button disabled={busy} className="rounded-md bg-accent px-3 py-1 text-xs font-medium text-accent-fg disabled:opacity-50">Send feedback</button>
            <button type="button" className="text-xs underline" onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </form>)}
      {err && <p role="alert" className="mt-1 text-xs text-danger">{err}</p>}
    </div>
  );
}
