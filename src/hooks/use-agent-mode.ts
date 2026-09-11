"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AGENT_MODES, DEFAULT_MODE, nextModeFromMessage, type AgentMode } from "@/lib/agent-mode";

/** Same naming convention as smart-cyto:current-session. */
export const MODE_STORAGE_KEY = "smart-cyto:agent-mode";

interface AgentLike {
  state?: Record<string, unknown>;
  setState?: (state: Record<string, unknown>) => void;
}

function readStoredMode(): AgentMode {
  try {
    const stored = localStorage.getItem(MODE_STORAGE_KEY);
    if (stored && (AGENT_MODES as readonly string[]).includes(stored)) return stored as AgentMode;
  } catch {
    // localStorage unavailable — fall through to the default
  }
  return DEFAULT_MODE;
}

/**
 * The composer's mode: remembered locally, mirrored into agent state so the
 * middleware can act on it, and flipped out of Plan by an explicit "run"/"execute"
 * (see nextModeFromMessage).
 */
export function useAgentMode(agent: AgentLike | null | undefined) {
  const [mode, setModeState] = useState<AgentMode>(DEFAULT_MODE);
  const agentRef = useRef(agent);
  agentRef.current = agent;

  const push = useCallback((next: AgentMode) => {
    const current = agentRef.current;
    // setState replaces, so spread — the same shape page.tsx uses for async_tasks.
    current?.setState?.({ ...(current.state ?? {}), mode: next });
  }, []);

  // Read after mount: localStorage is absent during SSR.
  useEffect(() => {
    const stored = readStoredMode();
    setModeState(stored);
    push(stored);
  }, [push]);

  const setMode = useCallback(
    (next: AgentMode) => {
      setModeState(next);
      try {
        localStorage.setItem(MODE_STORAGE_KEY, next);
      } catch {
        // the choice just won't survive reloads
      }
      push(next);
    },
    [push],
  );

  // Watch the newest user message for the Plan-mode escape hatch. These messages
  // are LangChain-shaped — `type: "human"`, no `role` — which the first version's
  // `role === "user"` test never matched, so the hatch could not fire in the app
  // while a unit test that supplied `role` passed. Keyed on the message id so a
  // re-render cannot apply the same text twice.
  const messages =
    (agent?.state?.messages as Array<{ id?: string; role?: string; type?: string; content?: unknown }>) ?? [];
  const lastUser = [...messages].reverse().find((m) => m?.role === "user" || m?.type === "human");
  const lastUserId = lastUser?.id ?? null;
  const lastUserText = (() => {
    const raw = lastUser?.content;
    if (typeof raw === "string") return raw;
    // ag-ui can send content as parts; the human messages here are strings, but a
    // part list must not silently read as empty text (that is what hid this bug).
    if (Array.isArray(raw)) {
      return raw.map((part) => (typeof part === "string" ? part : ((part as { text?: string })?.text ?? ""))).join(" ");
    }
    return "";
  })();
  const appliedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!lastUserId || appliedRef.current === lastUserId) return;
    appliedRef.current = lastUserId;
    const text = lastUserText;
    setModeState((current) => {
      const next = nextModeFromMessage(current, text);
      if (next !== current) {
        try {
          localStorage.setItem(MODE_STORAGE_KEY, next);
        } catch {
          /* ignore */
        }
        push(next);
      }
      return next;
    });
  }, [lastUserId, lastUserText, push]);

  return { mode, setMode };
}
