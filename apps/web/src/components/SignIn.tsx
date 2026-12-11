import { useState } from "react";
import { signIn, signUp } from "../lib/auth";

export function SignIn() {
  const [mode, setMode] = useState<"in" | "up">("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null); setNote(null);
    try {
      if (mode === "in") await signIn(email, password);
      else if (!(await signUp(email, password))) setNote("Check your email to confirm your account, then sign in.");
    } catch (e2) { setErr((e2 as Error).message); } finally { setBusy(false); }
  }
  return (
    <main className="mx-auto flex min-h-full max-w-sm flex-col justify-center gap-4 px-4">
      <h1 className="text-center text-2xl font-semibold">Refract <span className="text-accent">BI</span></h1>
      <form onSubmit={submit} className="space-y-3 rounded-xl border border-border bg-surface p-5" aria-label={mode === "in" ? "Sign in" : "Create account"}>
        <h2 className="font-semibold">{mode === "in" ? "Sign in" : "Create your account"}</h2>
        <label className="block text-sm">Email
          <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border bg-bg px-3 py-2" /></label>
        <label className="block text-sm">Password
          <input type="password" required minLength={8} autoComplete={mode === "in" ? "current-password" : "new-password"} value={password}
            onChange={(e) => setPassword(e.target.value)} className="mt-1 w-full rounded-lg border border-border bg-bg px-3 py-2" /></label>
        {err && <p role="alert" className="text-sm text-danger">{err}</p>}
        {note && <p role="status" className="text-sm text-accent">{note}</p>}
        <button disabled={busy} className="w-full rounded-lg bg-accent px-4 py-2 font-medium text-accent-fg disabled:opacity-50">
          {busy ? "…" : mode === "in" ? "Sign in" : "Create account"}</button>
        <button type="button" onClick={() => { setMode(mode === "in" ? "up" : "in"); setErr(null); setNote(null); }} className="w-full text-sm text-muted underline">
          {mode === "in" ? "New here? Create an account" : "Have an account? Sign in"}</button>
      </form>
    </main>
  );
}
