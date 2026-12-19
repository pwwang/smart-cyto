"use client";

import { useState, type ReactNode } from "react";
import { LogOut } from "lucide-react";
import type { AuthUser } from "@/lib/auth";

interface LogoutButtonProps {
  /** The signed-in user, or null in local/no-auth mode. */
  user: AuthUser | null;
  /** Called once the server has revoked the session, so the caller can reset. */
  onLoggedOut: () => void;
  /** Optional extra control shown beside the sign-out button. */
  settingsButton?: ReactNode;
}

/**
 * Sign-out control for the sidebar.
 *
 * `POST /auth/logout` both revokes the token server-side and clears the
 * `sc_session` cookie, so the client must not clear state on its own: a token
 * that is only dropped in the browser stays valid on the agent. The button
 * therefore waits for the response and reports a failure instead of pretending
 * the user is signed out.
 *
 * Renders nothing in local mode — there is no account to leave, and an
 * anonymous `local` session would immediately reappear after signing out.
 */
export function LogoutButton({ user, onLoggedOut, settingsButton }: LogoutButtonProps) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!user || user.id === "local") return null;

  async function handleLogout() {
    setError(null);
    setSubmitting(true);
    try {
      const res = await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "include",
      });
      if (!res.ok) {
        setError("Sign out failed");
        return;
      }
      onLoggedOut();
    } catch {
      setError("Unable to reach the server");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="shrink-0 border-t border-[var(--border)] px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-xs font-medium text-stone-700 dark:text-stone-300">
            {user.username}
          </div>
          <div className="text-[10px] text-stone-500 dark:text-stone-500">
            {submitting ? "Signing out…" : "Signed in"}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {settingsButton}
          <button
            type="button"
            onClick={handleLogout}
            disabled={submitting}
            title="Sign out"
            aria-label="Sign out"
            className="flex shrink-0 items-center gap-1 rounded px-2 py-1 text-xs text-stone-500 hover:bg-stone-200 hover:text-stone-800 disabled:opacity-50 dark:text-stone-400 dark:hover:bg-stone-700 dark:hover:text-stone-100"
          >
            <LogOut className="h-3.5 w-3.5" />
            Sign out
          </button>
        </div>
      </div>
      {error && (
        <p className="mt-1 text-[10px] text-red-600 dark:text-red-400" role="alert">
          {error} — you are still signed in
        </p>
      )}
    </div>
  );
}
