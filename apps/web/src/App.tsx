import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { AskPanel } from "./components/AskPanel";
import { CleanPanel } from "./components/CleanPanel";
import { DataSource } from "./components/DataSource";
import { DashboardView } from "./components/dashboard/DashboardView";
import { FeedbackPanel } from "./components/FeedbackPanel";
import { HistoryPanel } from "./components/HistoryPanel";
import { ProfileView } from "./components/ProfileView";
import { SignIn } from "./components/SignIn";
import { ThemeToggle } from "./components/ThemeToggle";
import { getHealth } from "./lib/api";
import { initAuth, signOut, supabaseConfigured, useAuth } from "./lib/auth";
import { likelyIssues } from "./lib/clean";
import { tabKeys } from "./lib/a11y";
import { useApp } from "./lib/store";

const TABS = [["ask", "Ask"], ["clean", "Clean"], ["dashboards", "Dashboards"], ["feedback", "Feedback"]] as const;

export default function App() {
  const health = useQuery({ queryKey: ["health"], queryFn: getHealth, retry: false });
  const ds = useApp((s) => s.dataset);
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  const auth = useAuth();
  const needsAuth = !!health.data && health.data.auth !== "dev";
  useEffect(() => { if (needsAuth) void initAuth(); }, [needsAuth]);

  if (needsAuth && !supabaseConfigured()) {
    return (
      <main className="mx-auto flex min-h-full max-w-md flex-col justify-center gap-2 px-4 text-center">
        <h1 className="text-xl font-semibold">Sign-in isn't configured</h1>
        <p className="text-sm text-muted">The API requires sign-in, but this app has no <code>VITE_SUPABASE_URL</code> / <code>VITE_SUPABASE_ANON_KEY</code>.</p>
      </main>);
  }
  if (needsAuth && !auth.ready) return <p role="status" className="p-6 text-muted">Loading…</p>;
  if (needsAuth && !auth.email) return <SignIn />;
  return (
    <div className="mx-auto flex min-h-full max-w-7xl flex-col gap-4 px-4 py-6">
      <a href="#main" className="skip-link">Skip to content</a>
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Refract <span className="text-accent">BI</span></h1>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted" role="status">
            {health.isPending ? "checking…" : health.isError ? <span className="text-danger">API offline</span>
              : `API v${health.data.version} · ${health.data.llm ? "Gemini on" : "keyword mode"}`}
          </span>
          {needsAuth && auth.email && (
            <span className="flex items-center gap-2 text-xs text-muted">{auth.email}
              <button onClick={() => void signOut()} className="underline">Sign out</button></span>)}
          <ThemeToggle />
        </div>
      </header>
      <main id="main" tabIndex={-1} className="grid flex-1 gap-4 outline-none md:grid-cols-[320px_1fr]">
        <div className={`min-w-0 space-y-4 ${ds ? "order-last md:order-none" : ""}`}>
          <DataSource />
          {ds && <ProfileView ds={ds} />}
          {ds && <HistoryPanel ds={ds} />}
        </div>
        {ds ? (
          <div className="space-y-3">
            <div role="tablist" aria-label="Workspace" className="flex gap-1 border-b border-border">
              {TABS.map(([t, name], i) => (
                <button key={t} id={`tab-${i}`} role="tab" aria-selected={tab === t} aria-controls="tabpanel" tabIndex={tab === t ? 0 : -1}
                  onClick={() => setTab(t)} onKeyDown={(e) => tabKeys(e, TABS.length, i, (n) => setTab(TABS[n][0]))}
                  className={`-mb-px border-b-2 px-3 py-1.5 text-sm ${tab === t ? "border-accent font-medium" : "border-transparent text-muted hover:text-inherit"}`}>
                  {name}
                  {t === "clean" && likelyIssues(ds) > 0 && (
                    <span className="ml-1.5 rounded-full bg-surface-2 px-1.5 text-xs" title="Columns that look like they need cleaning">{likelyIssues(ds)}</span>
                  )}
                </button>
              ))}
            </div>
            <div id="tabpanel" role="tabpanel" aria-labelledby={`tab-${TABS.findIndex(([t]) => t === tab)}`} className="space-y-3">
              {tab === "ask" && <AskPanel ds={ds} />}
              {tab === "clean" && <CleanPanel key={ds.id} ds={ds} />}
              {tab === "dashboards" && <DashboardView key={ds.id} ds={ds} />}
              {tab === "feedback" && <FeedbackPanel key={ds.id} ds={ds} />}
            </div>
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
