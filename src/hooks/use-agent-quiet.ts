"use client";

import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { isQuiet } from "@/lib/session-sync";

const QUIET_POLL_MS = 250;

interface QuietAgent {
  isRunning?: boolean;
  subscribe?: (handlers: {
    onEvent: () => void;
    onMessagesChanged: () => void;
    onStateChanged: () => void;
    onRunInitialized: () => void;
    onRunFinalized: () => void;
  }) => { unsubscribe: () => void };
}

/**
 * Reports whether an active run's stream has gone quiet long enough to show
 * the thinking indicator. Every agent event resets the clock; a short poll
 * flips the flag once the quiet window passes (or the run ends), without
 * re-rendering on ticks that did not change the answer.
 *
 * Returns `lastEventAtRef` so the caller's stale-stream watchdog can share the
 * same clock instead of opening a second subscription.
 */
export function useAgentQuiet(
  agent: QuietAgent | null | undefined,
  isReady: boolean,
  sessionId: string | null
): { quiet: boolean; lastEventAtRef: MutableRefObject<number> } {
  const [quiet, setQuiet] = useState(false);
  const lastEventAtRef = useRef<number>(Date.now());
  const agentRef = useRef(agent);
  agentRef.current = agent;

  // A session switch starts with a fresh clock and no indicator, so the
  // previous session's last event cannot leak into the new one.
  useEffect(() => {
    lastEventAtRef.current = Date.now();
    setQuiet(false);
    const ag = agentRef.current;
    if (!ag?.subscribe) return;
    const touch = () => {
      lastEventAtRef.current = Date.now();
      setQuiet(false);
    };
    const subscription = ag.subscribe({
      onEvent: touch,
      onMessagesChanged: touch,
      onStateChanged: touch,
      onRunInitialized: touch,
      onRunFinalized: touch,
    });
    return () => subscription.unsubscribe();
  }, [isReady, sessionId]);

  useEffect(() => {
    const id = setInterval(() => {
      const next = isQuiet(
        Boolean(agentRef.current?.isRunning),
        Date.now(),
        lastEventAtRef.current
      );
      setQuiet((prev) => (prev === next ? prev : next));
    }, QUIET_POLL_MS);
    return () => clearInterval(id);
  }, []);

  return { quiet, lastEventAtRef };
}
