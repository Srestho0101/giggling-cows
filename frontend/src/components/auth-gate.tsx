"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { apiRequest, apiRoutes, ApiError } from "@/lib/api";
import { getSupabaseBrowserClient, hasSupabaseConfig } from "@/lib/supabase";

const DEV_TOKEN_KEY = "cow-farm-dev-token";

export function AuthGate({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;

    async function validateSession() {
      const devToken =
        process.env.NEXT_PUBLIC_ENABLE_DEV_LOGIN === "true"
          ? window.sessionStorage.getItem(DEV_TOKEN_KEY)
          : null;
      if (!devToken && !hasSupabaseConfig()) {
        router.replace(`/login?next=${encodeURIComponent(pathname)}`);
        return;
      }

      try {
        if (!devToken) {
          const { data, error: sessionError } =
            await getSupabaseBrowserClient().auth.getSession();
          if (sessionError) throw sessionError;
          if (!data.session) {
            router.replace(`/login?next=${encodeURIComponent(pathname)}`);
            return;
          }
        }
        await apiRequest(apiRoutes.auth.me);
        if (active) setReady(true);
      } catch (cause) {
        if (cause instanceof ApiError && cause.status === 403) {
          if (active) {
            setError(
              "This account does not have an active farm membership. Ask your farm administrator for an invitation.",
            );
          }
          return;
        }
        if (cause instanceof ApiError && cause.status === 401) {
          if (devToken) window.sessionStorage.removeItem(DEV_TOKEN_KEY);
          else if (hasSupabaseConfig()) await getSupabaseBrowserClient().auth.signOut();
          router.replace(`/login?next=${encodeURIComponent(pathname)}`);
          return;
        }
        if (active) {
          setError(cause instanceof Error ? cause.message : "Could not verify your account.");
        }
      }
    }

    void validateSession();
    return () => {
      active = false;
    };
  }, [pathname, router]);

  if (error) {
    return (
      <main className="grid min-h-screen place-items-center bg-canvas px-4">
        <section className="w-full max-w-lg rounded-lg border border-line bg-surface p-6">
          <h1 className="text-lg font-semibold text-ink">Unable to open your farm</h1>
          <p className="mt-2 text-sm text-muted">{error}</p>
          <button
            type="button"
            className="mt-5 rounded-md bg-accent px-4 py-2 text-sm font-semibold text-on-accent"
            onClick={() => router.replace("/login")}
          >
            Return to sign in
          </button>
        </section>
      </main>
    );
  }

  if (!ready) {
    return (
      <main className="grid min-h-screen place-items-center bg-canvas text-sm text-muted">
        Checking your sign-in…
      </main>
    );
  }

  return children;
}
