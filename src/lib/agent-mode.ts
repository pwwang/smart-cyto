/**
 * The three agent modes offered by the composer selector.
 *
 * The strings here are the contract with `agent/src/mode_middleware.py`, which
 * reads the same values out of agent state and picks its instruction file.
 */
export const AGENT_MODES = ["agent", "plan", "ask"] as const;
export type AgentMode = (typeof AGENT_MODES)[number];

export const DEFAULT_MODE: AgentMode = "agent";

export const MODE_LABELS: Record<AgentMode, string> = {
  agent: "Agent",
  plan: "Plan",
  ask: "Ask",
};

export const MODE_HINTS: Record<AgentMode, string> = {
  agent: "Works normally: plans only when a request needs it.",
  plan: "Proposes an editable plan and waits for approval before each run.",
  ask: "Answers without calling any tool.",
};

/** First word of an explicit instruction to go ahead — the Plan-mode escape hatch. */
const RUN_VERBS = new Set(["run", "execute", "go", "do", "start", "proceed"]);

/**
 * Plan mode is sticky, with one documented exit: the user's own instruction to
 * run the thing. Only the message's FIRST word counts, so "can you run it?"
 * stays a question and keeps the mode. Ask is never flipped automatically —
 * surprising the user by re-enabling tools would be worse than asking again.
 */
export function nextModeFromMessage(mode: AgentMode, text: string | null | undefined): AgentMode {
  if (mode !== "plan") return mode;
  const first = (text ?? "").trim().toLowerCase().split(/\s+/)[0]?.replace(/[^a-z]/g, "") ?? "";
  return RUN_VERBS.has(first) ? "agent" : mode;
}
