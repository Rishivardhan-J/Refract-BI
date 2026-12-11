import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { AskPanel } from "./components/AskPanel";
import { CleanPanel } from "./components/CleanPanel";
import { DataSource } from "./components/DataSource";
import { HistoryPanel } from "./components/HistoryPanel";
import { ProfileView } from "./components/ProfileView";
import { ThemeToggle } from "./components/ThemeToggle";
import { getHealth } from "./lib/api";
import { likelyIssues } from "./lib/clean";
import { useApp } from "./lib/store";

export default function App() {
  const health = useQuery({ queryKey: ["health"], queryFn: getHealth, retry: false });
  const ds = useApp((s) => s.dataset);
  const [tab, setTab] = useState<"ask" | "clean">("ask");
  return (
    <div className="mx-auto flex min-h-full max-w-6xl flex-col gap-4 px-4 py-6">
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Refract <span className="text-accent">BI</span></h1>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted" role="status">
            {health.isPending ? "checking…" : health.isError ? <span className="text-danger">API offline</span>
              : `API v${health.data.version} · ${health.data.llm ? "Gemini on" : "keyword mode"}`}
          </span>
          <ThemeToggle />
        </div>
      </header>
      <main className="grid flex-1 gap-4 md:grid-cols-[320px_1fr]">
        <div className="min-w-0 space-y-4">
          <DataSource />
          {ds && <ProfileView ds={ds} />}
          {ds && <HistoryPanel ds={ds} />}
        </div>
        {ds ? (
          <div className="space-y-3">
            <div role="tablist" aria-label="Workspace" className="flex gap-1 border-b border-border">
              {(["ask", "clean"] as const).map((t) => (
                <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
                  className={`-mb-px border-b-2 px-3 py-1.5 text-sm ${tab === t ? "border-accent font-medium" : "border-transparent text-muted hover:text-inherit"}`}>
                  {t === "ask" ? "Ask" : "Clean"}
                  {t === "clean" && likelyIssues(ds) > 0 && (
                    <span className="ml-1.5 rounded-full bg-surface-2 px-1.5 text-xs" title="Columns that look like they need cleaning">{likelyIssues(ds)}</span>
                  )}
                </button>
              ))}
            </div>
            {tab === "ask" ? <AskPanel ds={ds} /> : <CleanPanel key={ds.id} ds={ds} />}
          </div>
        ) : (
          <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border p-10 text-center">
            <p className="text-2xl font-semibold">One question in. Every view out.</p>
            <p className="text-muted">Upload a file or load the sample data to start asking.</p>
          </div>
        )}
      </main>
    </div>
  );
}
