"use client";

import { useState, type FormEvent } from "react";
import type { AuthUser } from "@/lib/auth";

interface LoginGateProps {
  onAuthenticated: (user: AuthUser) => void;
}

export function LoginGate({ onAuthenticated }: LoginGateProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const endpoint =
        mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ username, password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(
          (data as { detail?: string; error?: string }).detail ||
            (data as { error?: string }).error ||
            "Authentication failed"
        );
        return;
      }
      onAuthenticated((data as { user: AuthUser }).user);
    } catch {
      setError("Unable to reach authentication server");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-stone-50 dark:bg-stone-950 p-4">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-lg border border-stone-200 dark:border-stone-800 bg-[var(--background)] p-6 shadow-sm space-y-4"
      >
        <div>
          <h1 className="text-lg font-semibold text-stone-900 dark:text-stone-100">
            {mode === "login" ? "Sign in to Smart-Cyto" : "Create an account"}
          </h1>
          <p className="text-xs text-stone-500 dark:text-stone-400 mt-1">
            {mode === "login"
              ? "Enter your credentials to access your workspace."
              : "Password must be at least 8 characters."}
          </p>
        </div>

        <div className="space-y-2">
          <label className="block text-xs font-medium text-stone-700 dark:text-stone-300">
            Username
            <input
              type="text"
              required
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="mt-1 w-full rounded border border-stone-300 dark:border-stone-700 bg-transparent px-3 py-1.5 text-sm text-stone-900 dark:text-stone-100 focus:outline-none focus:ring-1 focus:ring-stone-400"
            />
          </label>
          <label className="block text-xs font-medium text-stone-700 dark:text-stone-300">
            Password
            <input
              type="password"
              required
              minLength={mode === "register" ? 8 : 1}
              autoComplete={
                mode === "login" ? "current-password" : "new-password"
              }
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 w-full rounded border border-stone-300 dark:border-stone-700 bg-transparent px-3 py-1.5 text-sm text-stone-900 dark:text-stone-100 focus:outline-none focus:ring-1 focus:ring-stone-400"
            />
          </label>
        </div>

        {error && (
          <p className="text-xs text-red-600 dark:text-red-400" role="alert">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded bg-stone-900 dark:bg-stone-100 px-3 py-2 text-sm font-medium text-stone-50 dark:text-stone-900 hover:opacity-90 disabled:opacity-50"
        >
          {submitting
            ? "Please wait…"
            : mode === "login"
              ? "Sign in"
              : "Register"}
        </button>

        <div className="text-center">
          <button
            type="button"
            onClick={() => {
              setError(null);
              setMode(mode === "login" ? "register" : "login");
            }}
            className="text-xs text-stone-500 hover:text-stone-800 dark:text-stone-400 dark:hover:text-stone-200 underline"
          >
            {mode === "login"
              ? "Need an account? Register"
              : "Already have an account? Sign in"}
          </button>
        </div>
      </form>
    </div>
  );
}
