import { useState } from "react";
import type { Dataset } from "../lib/api";
import { likelyIssues } from "../lib/clean";
import { dismissGuide, guideDismissed } from "../lib/samples";
import { useApp } from "../lib/store";

/** One calm line that says what to do next. State-driven, not a tour overlay; the user can dismiss it for good. */
export function GuideStrip({ ds, onAsk }: { ds: Dataset; onAsk: (q: string) => void }) {
  const [gone, setGone] = useState(guideDismissed());
  const { turns, tour, setTour, setTab } = useApp();
  const answered = turns.some((t) => t.status === "done" && t.answer);
  const explained = turns.some((t) => t.status === "done" && t.why);
  const issues = likelyIssues(ds);
  const act = "rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-accent-fg";

  let text = "", step = "", button: [string, () => void] | null = null;
  if (tour && !explained) {
    if (!answered) { step = "Tour 1 of 3"; text = "Start with a plain question."; button = ["Ask “Total amount by region”", () => onAsk("Total amount by region")]; }
    else { step = "Tour 2 of 3"; text = "Now ask why a number moved. Every claim links to the query behind it."; button = ["Ask “Why did total amount drop?”", () => onAsk("Why did total amount drop?")]; }
  } else if (tour) {
    step = "Tour 3 of 3"; text = "Pin any answer to a dashboard, then filter, edit and share it from the Dashboards tab."; button = ["Open Dashboards", () => { setTour(false); setTab("dashboards"); }];
  } else if (gone) return null;
  else if (issues > 0 && turns.length === 0) { text = "This file looks like it needs tidying. Review the proposed fixes first; nothing changes until you approve it."; button = ["Open Clean", () => setTab("clean")]; }
  else if (turns.length === 0) text = "Pick a suggested question below, or type your own.";
  else if (answered) { text = "Like an answer? Press Pin on it to start a dashboard you can filter, edit and share."; button = ["Open Dashboards", () => setTab("dashboards")]; }
  else return null;

  return (
    <div role="region" aria-label="Next step" className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border border-border bg-surface-2 px-3 py-2 text-sm">
      {step && <span className="text-xs font-semibold text-accent">{step}</span>}
      <span className="min-w-[14rem] flex-1">{text}</span>
      {button && <button onClick={button[1]} className={act}>{button[0]}</button>}
      <button onClick={() => { if (tour) setTour(false); else { dismissGuide(); setGone(true); } }} className="text-xs text-muted underline">
        {tour ? "End tour" : "Dismiss"}</button>
    </div>
  );
}
