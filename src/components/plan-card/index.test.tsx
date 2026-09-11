import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PlanCard } from "./index";
import { normalizePlan } from "@/lib/plan";

// This repo runs vitest without `globals` or a setup file, so React Testing
// Library's automatic cleanup is off: without this, the first test's card
// stays mounted and the next one's inputs are found twice.
afterEach(cleanup);

const plan = normalizePlan({
  goal: "Annotate the 12-sample PBMC dataset",
  steps: [{ title: "Load and QC" }, { title: "Cluster and annotate" }],
  assumptions: ["data is staged"],
  open_questions: [],
});

describe("PlanCard", () => {
  it("shows the goal, the numbered steps and the assumptions", () => {
    render(<PlanCard plan={plan} onDecide={() => {}} />);
    expect(screen.getByText("Annotate the 12-sample PBMC dataset")).toBeTruthy();
    expect(screen.getByDisplayValue("Load and QC")).toBeTruthy();
    expect(screen.getByDisplayValue("Cluster and annotate")).toBeTruthy();
    expect(screen.getByText(/data is staged/)).toBeTruthy();
  });

  it("lets a step be edited and returns the edited plan on approve", () => {
    const onDecide = vi.fn();
    render(<PlanCard plan={plan} onDecide={onDecide} />);
    fireEvent.change(screen.getByDisplayValue("Load and QC"), { target: { value: "Load, QC and merge" } });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));
    const payload = JSON.parse(onDecide.mock.calls[0][0]);
    expect(payload.status).toBe("approved");
    expect(payload.plan.steps[0].title).toBe("Load, QC and merge");
    expect(payload.plan.steps).toHaveLength(2);
  });

  it("adds and removes steps", () => {
    const onDecide = vi.fn();
    render(<PlanCard plan={plan} onDecide={onDecide} />);
    fireEvent.click(screen.getByRole("button", { name: /add step/i }));
    fireEvent.change(screen.getByLabelText("Step 3 title"), { target: { value: "Report composition" } });
    fireEvent.click(screen.getAllByRole("button", { name: /remove step/i })[0]);
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));
    const payload = JSON.parse(onDecide.mock.calls[0][0]);
    expect(payload.plan.steps.map((s: { title: string }) => s.title)).toEqual([
      "Cluster and annotate",
      "Report composition",
    ]);
  });

  it("reorders steps without drag", () => {
    const onDecide = vi.fn();
    render(<PlanCard plan={plan} onDecide={onDecide} />);
    fireEvent.click(screen.getAllByRole("button", { name: /move step down/i })[0]);
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));
    const payload = JSON.parse(onDecide.mock.calls[0][0]);
    expect(payload.plan.steps.map((s: { title: string }) => s.title)).toEqual([
      "Cluster and annotate",
      "Load and QC",
    ]);
  });

  it("sends a revision note instead of approving", () => {
    const onDecide = vi.fn();
    render(<PlanCard plan={plan} onDecide={onDecide} />);
    fireEvent.change(screen.getByLabelText(/notes/i), { target: { value: "keep it to one pass" } });
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
    const payload = JSON.parse(onDecide.mock.calls[0][0]);
    expect(payload.status).toBe("cancelled");
    expect(payload.notes).toBe("keep it to one pass");
  });
});
