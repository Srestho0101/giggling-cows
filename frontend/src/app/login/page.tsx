"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { getSupabaseBrowserClient, hasSupabaseConfig } from "@/lib/supabase";

const DEV_TOKEN_KEY = "cow-farm-dev-token";

function safeNextPath(value: string | null): string {
  return value?.startsWith("/") && !value.startsWith("//") ? value : "/today";
}

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const hasDevLogin = process.env.NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true";
  const hasAuthConfig = hasSupabaseConfig();

  function getNextPath(): string {
    return safeNextPath(new URLSearchParams(window.location.search).get("next"));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const { error: signInError } = await getSupabaseBrowserClient().auth.signInWithPassword({
        email: email.trim(),
        password,
      });
      if (signInError) throw signInError;
      router.replace(getNextPath());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  }

  function signInAsDevAccount(role: "admin" | "manager" | "data_entry") {
    window.sessionStorage.setItem(DEV_TOKEN_KEY, `dev-user:${role}`);
    router.replace(getNextPath());
  }

  return (
    <main className="grid min-h-screen place-items-center bg-canvas px-4 py-8">
      <section className="w-full max-w-sm rounded-lg border border-line bg-surface p-6">
        <div className="flex items-center gap-2.5">
          <svg viewBox="0 0 28 28" className="size-7 shrink-0" aria-hidden="true">
            <rect width="28" height="28" rx="7" fill="var(--hay)" />
            <path d="M14 6c-3 4.5-6 8-6 11a6 6 0 0 0 12 0c0-3-3-6.5-6-11Z" fill="#0b0d0f" />
          </svg>
          <span className="text-base font-bold text-ink">Cow Farm</span>
        </div>

        <h1 className="mt-6 text-lg font-semibold text-ink">Sign in to your farm</h1>
        <p className="mt-1 text-sm text-muted">Use the account invited by your farm administrator.</p>

        {hasAuthConfig ? (
          <form className="mt-6 space-y-4" onSubmit={handleSubmit}>
            <label className="block text-sm font-medium text-ink">
              Email
              <input
                autoComplete="email"
                className="mt-1.5 w-full rounded-md border border-line bg-canvas px-3 py-2 text-ink outline-none focus:border-accent"
                onChange={(event) => setEmail(event.target.value)}
                required
                type="email"
                value={email}
              />
            </label>
            <label className="block text-sm font-medium text-ink">
              Password
              <input
                autoComplete="current-password"
                className="mt-1.5 w-full rounded-md border border-line bg-canvas px-3 py-2 text-ink outline-none focus:border-accent"
                onChange={(event) => setPassword(event.target.value)}
                required
                type="password"
                value={password}
              />
            </label>
            {error && <p className="text-sm text-danger" role="alert">{error}</p>}
            <button
              className="w-full rounded-md bg-accent px-4 py-2.5 text-sm font-semibold text-on-accent disabled:cursor-not-allowed disabled:opacity-60"
              disabled={busy}
              type="submit"
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
        ) : (
          <p className="mt-5 rounded-md border border-line bg-canvas p-3 text-sm text-muted">
            Sign-in is not configured. Set <code>NEXT_PUBLIC_SUPABASE_URL</code> and{" "}
            <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code> in the frontend environment.
          </p>
        )}

        {hasDevLogin && (
          <div className="mt-6 border-t border-line pt-4">
            <p className="text-xs font-medium uppercase tracking-wide text-muted">Local development</p>
            <div className="mt-3 grid grid-cols-2 gap-2">
              {(["admin", "manager", "data_entry"] as const).map((role) => (
                <button
                  key={role}
                  className="rounded-md border border-line px-3 py-2 text-sm text-ink hover:bg-canvas"
                  onClick={() => signInAsDevAccount(role)}
                  type="button"
                >
                  {role === "data_entry" ? "Data entry" : role}
                </button>
              ))}
            </div>
          </div>
        )}
      </section>
    </main>
  );
}
