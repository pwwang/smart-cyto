import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModeSelector } from "./index";

// This repo runs vitest without `globals` or a setup file, so React Testing
// Library's automatic cleanup is off: without this, the first test's <select>
// stays mounted and the next one's getByRole("combobox") finds two.
afterEach(cleanup);

describe("ModeSelector", () => {
  it("offers exactly Agent, Plan and Ask", () => {
    render(<ModeSelector mode="agent" onChange={() => {}} />);
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Agent", "Plan", "Ask"]);
  });

  it("shows the current mode", () => {
    render(<ModeSelector mode="plan" onChange={() => {}} />);
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("plan");
  });

  it("reports a change and explains the modes", () => {
    const onChange = vi.fn();
    const { rerender } = render(<ModeSelector mode="agent" onChange={onChange} />);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "ask" } });
    expect(onChange).toHaveBeenCalledWith("ask");
    // The selector is controlled: the hint describes the mode it was *given*, so
    // it only follows the change once the parent hands the new mode back — which
    // is exactly what page.tsx does with the hook's state.
    rerender(<ModeSelector mode="ask" onChange={onChange} />);
    expect(screen.getByRole("combobox").getAttribute("title")).toMatch(/without calling any tool/i);
  });
});
