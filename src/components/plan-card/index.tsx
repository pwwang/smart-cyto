"use client";

import { useState } from "react";
import { ArrowDown, ArrowUp, ListChecks, Plus, Trash2 } from "lucide-react";
import { MAX_PLAN_STEPS, planResult, type Plan, type PlanStatus } from "@/lib/plan";

interface PlanCardProps {
  plan: Plan;
  /** Receives the tool-result string: JSON of {status, plan, notes}. */
  onDecide: (result: string) => void;
}

/**
 * The editable plan. Every edit is local state; nothing is sent to the agent
 * until a decision, and the decision carries the *edited* plan — the agent is
 * told to treat the tool result as what the user actually agreed to.
 */
export function PlanCard({ plan, onDecide }: PlanCardProps) {
  const [steps, setSteps] = useState(plan.steps);
  const [notes, setNotes] = useState("");

  const decide = (status: PlanStatus) =>
    onDecide(planResult(status, { ...plan, steps }, notes.trim()));

  const patch = (index: number, field: "title" | "detail", value: string) =>
    setSteps((current) => current.map((s, i) => (i === index ? { ...s, [field]: value } : s)));

  const move = (index: number, delta: -1 | 1) =>
    setSteps((current) => {
      const next = [...current];
      const target = index + delta;
      if (target < 0 || target >= next.length) return current;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });

  return (
    <div className="my-2 rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--secondary)] p-3">
      <div className="flex items-start gap-2 text-sm font-medium text-[var(--foreground)]">
        <ListChecks className="mt-0.5 h-4 w-4 shrink-0" />
        <span>Proposed plan — edit anything, then approve</span>
      </div>

      <p className="mt-2 text-sm text-[var(--foreground)]">{plan.goal}</p>

      <ol className="mt-2 space-y-1.5">
        {steps.map((step, index) => (
          <li key={index} className="flex items-center gap-1.5">
            <span className="w-4 shrink-0 text-xs text-[var(--muted-foreground)]">{index + 1}.</span>
            <input
              aria-label={`Step ${index + 1} title`}
              value={step.title}
              onChange={(e) => patch(index, "title", e.target.value)}
              className="min-w-0 flex-1 rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-xs"
            />
            <button aria-label="Move step up" onClick={() => move(index, -1)} className="rounded p-1 hover:bg-[var(--background)]">
              <ArrowUp className="h-3 w-3" />
            </button>
            <button aria-label="Move step down" onClick={() => move(index, 1)} className="rounded p-1 hover:bg-[var(--background)]">
              <ArrowDown className="h-3 w-3" />
            </button>
            <button
              aria-label="Remove step"
              onClick={() => setSteps((current) => current.filter((_, i) => i !== index))}
              className="rounded p-1 hover:bg-[var(--background)]"
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </li>
        ))}
      </ol>

      {steps.length < MAX_PLAN_STEPS && (
        <button
          onClick={() => setSteps((current) => [...current, { title: "", detail: "" }])}
          className="mt-1.5 flex items-center gap-1 text-xs text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
        >
          <Plus className="h-3 w-3" /> Add step
        </button>
      )}

      {plan.assumptions.length > 0 && (
        <p className="mt-2 text-xs text-[var(--muted-foreground)]">Assumed: {plan.assumptions.join("; ")}</p>
      )}
      {plan.openQuestions.length > 0 && (
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">Open: {plan.openQuestions.join("; ")}</p>
      )}

      <label className="mt-2 block text-xs text-[var(--muted-foreground)]" htmlFor="plan-notes">
        Notes for the agent (optional)
      </label>
      <input
        id="plan-notes"
        aria-label="Notes for the agent"
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        placeholder="e.g. skip the QC report this time"
        className="mt-1 w-full rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-xs"
      />

      <div className="mt-2 flex gap-2">
        <button
          onClick={() => decide("approved")}
          className="rounded-[var(--radius-block)] border border-[var(--border)] bg-[var(--background)] px-3 py-1 text-xs font-medium"
        >
          Approve and run
        </button>
        <button
          onClick={() => decide("cancelled")}
          className="rounded-[var(--radius-block)] border border-[var(--border)] px-3 py-1 text-xs"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
