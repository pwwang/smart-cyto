"use client";

import { AGENT_MODES, MODE_HINTS, MODE_LABELS, type AgentMode } from "@/lib/agent-mode";

/**
 * Mode selector for the composer. A native <select> on purpose: it is keyboard
 * and screen-reader correct for free, and the app has no popover primitive that
 * would beat it for three options.
 */
export function ModeSelector({ mode, onChange }: { mode: AgentMode; onChange: (mode: AgentMode) => void }) {
  return (
    <select
      aria-label="Agent mode"
      title={MODE_HINTS[mode]}
      value={mode}
      onChange={(event) => onChange(event.target.value as AgentMode)}
      className="mb-1 shrink-0 rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--secondary)] px-2 py-1.5 text-xs text-[var(--foreground)]"
    >
      {AGENT_MODES.map((value) => (
        <option key={value} value={value}>
          {MODE_LABELS[value]}
        </option>
      ))}
    </select>
  );
}
