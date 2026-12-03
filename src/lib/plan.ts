/** The plan shape shared by the plan card, its tests and the agent's tool contract. */
export interface PlanStep {
  title: string;
  detail: string;
}

export interface Plan {
  goal: string;
  steps: PlanStep[];
  assumptions: string[];
  openQuestions: string[];
}

/** A plan longer than this is not a plan, it is a project — the card cannot show it either. */
export const MAX_PLAN_STEPS = 12;

interface DraftStep {
  title?: unknown;
  detail?: unknown;
}

/** Coerce whatever the model sent into a plan the card can render. Never throws. */
export function normalizePlan(input: unknown): Plan {
  const draft = (input ?? {}) as {
    goal?: unknown;
    steps?: DraftStep[];
    assumptions?: unknown[];
    open_questions?: unknown[];
  };
  const strings = (value: unknown): string[] =>
    Array.isArray(value) ? value.map((v) => String(v).trim()).filter(Boolean) : [];
  const steps = (Array.isArray(draft.steps) ? draft.steps : [])
    .map((s) => ({ title: String(s?.title ?? "").trim(), detail: String(s?.detail ?? "").trim() }))
    .filter((s) => s.title.length > 0)
    .slice(0, MAX_PLAN_STEPS);
  return {
    goal: String(draft.goal ?? "").trim(),
    steps,
    assumptions: strings(draft.assumptions),
    openQuestions: strings(draft.open_questions),
  };
}

export type PlanStatus = "approved" | "revised" | "cancelled";

/**
 * The tool result the agent receives. It is JSON because a tool result is a
 * string on the wire, and the plan must come back structurally intact: the
 * agent treats *this* plan — not its own draft — as what the user agreed to.
 */
export function planResult(status: PlanStatus, plan: Plan, notes = ""): string {
  return JSON.stringify({ status, plan, notes });
}

/** The decision the user made, parsed back out of the tool result the agent received. */
export function decisionFrom(result: unknown): { status: string; plan: Plan; notes: string } {
  try {
    const parsed = JSON.parse(typeof result === "string" ? result : JSON.stringify(result ?? null));
    return {
      status: String(parsed?.status ?? "unknown"),
      plan: normalizePlan(parsed?.plan),
      notes: String(parsed?.notes ?? ""),
    };
  } catch {
    // Not ours (or truncated): keep the text rather than showing nothing.
    return { status: "unknown", plan: normalizePlan(null), notes: String(result ?? "") };
  }
}
