import { useQuery } from "@tanstack/react-query";
import { AskPanel } from "./components/AskPanel";
import { DataSource } from "./components/DataSource";
import { ProfileView } from "./components/ProfileView";
import { ThemeToggle } from "./components/ThemeToggle";
import { getHealth } from "./lib/api";
import { useApp } from "./lib/store";

export default function App() {
  const health = useQuery({ queryKey: ["health"], queryFn: getHealth, retry: false });
  const ds = useApp((s) => s.dataset);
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
        <div className="space-y-4">
          <DataSource />
          {ds && <ProfileView ds={ds} />}
        </div>
        {ds ? <AskPanel ds={ds} /> : (
          <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border p-10 text-center">
            <p className="text-2xl font-semibold">One question in. Every view out.</p>
            <p className="text-muted">Upload a file or load the sample data to start asking.</p>
          </div>
        )}
      </main>
    </div>
  );
}
