import { useEffect, useRef, useState } from "react";
import { startTileWhy, streamRun, type CrossFilter, type FilterValues, type RunEvent, type WhyEvent } from "../../lib/api";
import { WhyView } from "../WhyView";

type State = { status: "running"; steps: string[] } | { status: "done"; why: WhyEvent; runId: string } | { status: "message"; text: string; error: boolean };

/** "Why did this tile change?": the dashboard's current filters are merged server-side, then the run is streamed. */
export function WhyDialog({ dashId, tileId, title, filters, cross, onClose }: {
  dashId: string; tileId: string; title: string; filters: FilterValues; cross: CrossFilter[]; onClose: () => void;
}) {
  const [s, setS] = useState<State>({ status: "running", steps: [] });
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let stop = () => {};
    let live = true;
    startTileWhy(dashId, tileId, filters, cross).then(({ run_id }) => {
      if (!live) return;
      stop = streamRun(run_id, (e: RunEvent) => {
        if (!live) return;
        if (e.type === "step") setS((c) => (c.status === "running" ? { status: "running", steps: [...c.steps.filter((x) => x !== e.data.label), e.data.label] } : c));
        else if (e.type === "why") setS({ status: "done", why: e.data, runId: run_id });
        else if (e.type === "clarify" || e.type === "error") setS({ status: "message", text: e.data.message, error: e.type === "error" });
      });
    }).catch((err: Error) => live && setS({ status: "message", text: err.message, error: true }));
    return () => { live = false; stop(); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    ref.current?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-auto bg-black/40 p-4" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={`Why did ${title} change?`}
        className="mt-8 w-full max-w-2xl rounded-xl border border-border bg-surface p-4 shadow-xl outline-none">
        <div className="flex items-start justify-between gap-2">
          <h3 className="text-sm font-medium text-muted">Why did “{title}” change?</h3>
          <button onClick={onClose} aria-label="Close" className="rounded px-2 text-muted hover:bg-surface-2">✕</button>
        </div>
        {s.status === "running" && <ol role="status" className="mt-2 space-y-1 text-sm text-muted">{s.steps.map((x) => <li key={x}>… {x}</li>)}{s.steps.length === 0 && <li>… Starting</li>}</ol>}
        {s.status === "message" && <p role={s.error ? "alert" : "status"} className={`mt-2 text-sm ${s.error ? "text-danger" : ""}`}>{s.text}</p>}
        {s.status === "done" && <WhyView e={s.why} runId={s.runId} />}
      </div>
    </div>
  );
}
