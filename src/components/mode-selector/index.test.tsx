import { readFileSync } from "node:fs";
import path from "node:path";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AGENT_MODES, MODE_HINTS, MODE_LABELS } from "@/lib/agent-mode";
import { ModeSelector } from "./index";

// This repo runs vitest without `globals` or a setup file, so React Testing
// Library's automatic cleanup is off: without this, the first test's listbox
// stays mounted and the next one's getByRole("listbox") finds two.
afterEach(cleanup);

const openList = () => fireEvent.click(screen.getByRole("button"));
const activeOptionId = () =>
  screen.getByRole("listbox").getAttribute("aria-activedescendant");

describe("ModeSelector", () => {
  it("shows the current mode, and follows a new one", () => {
    const { rerender } = render(<ModeSelector mode="agent" onChange={() => {}} />);
    const button = screen.getByRole("button", { name: "Agent mode: Agent" });
    expect(button.getAttribute("title")).toBe(MODE_HINTS.agent);

    rerender(<ModeSelector mode="ask" onChange={() => {}} />);
    // The control is controlled: it follows the mode the parent hands back,
    // which is what page.tsx does with the hook's state.
    expect(screen.getByRole("button", { name: "Agent mode: Ask" })).toBeTruthy();
  });

  it("offers every mode with its hint", () => {
    render(<ModeSelector mode="agent" onChange={() => {}} />);
    openList();
    expect(screen.getByRole("listbox", { name: "Agent mode" })).toBeTruthy();
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(
      AGENT_MODES.map((mode) => MODE_LABELS[mode] + MODE_HINTS[mode]),
    );
  });

  it("reports the mode picked and closes", () => {
    const onChange = vi.fn();
    render(<ModeSelector mode="agent" onChange={onChange} />);
    openList();
    fireEvent.click(screen.getByRole("option", { name: /^Ask/ }));
    expect(onChange).toHaveBeenCalledWith("ask");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape and on a click outside", () => {
    render(<ModeSelector mode="agent" onChange={() => {}} />);
    openList();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();

    openList();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("listbox")).toBeNull();

    openList();
    fireEvent.mouseDown(screen.getByRole("button"));
    expect(screen.getByRole("listbox")).toBeTruthy();
  });

  it("walks the options with the arrow keys and picks with Enter", () => {
    const onChange = vi.fn();
    render(<ModeSelector mode="agent" onChange={onChange} />);
    openList();
    const ids = screen.getAllByRole("option").map((option) => option.id);
    // Opens on the mode being shown, so the highlight and the check agree.
    expect(activeOptionId()).toBe(ids[0]);

    const arrow = (key: string) =>
      fireEvent.keyDown(screen.getByRole("button"), { key });
    arrow("ArrowUp"); // wraps to the last option
    expect(activeOptionId()).toBe(ids[AGENT_MODES.length - 1]);
    arrow("ArrowDown");
    expect(activeOptionId()).toBe(ids[0]);
    arrow("ArrowDown");
    expect(activeOptionId()).toBe(ids[1]);

    arrow("Enter");
    expect(onChange).toHaveBeenCalledWith(AGENT_MODES[1]);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("docks the control to the composer's bottom row on multiline input", () => {
    const css = readFileSync(
      path.resolve(process.cwd(), "src/app/globals.css"),
      "utf8",
    );
    const match = css.match(
      /\.composer-with-mode \.agent-mode-control\s*\{([^}]*)\}/,
    );
    expect(match).not.toBeNull();
    const block = match![1];
    expect(block).toMatch(/bottom:\s*12px/);
    expect(block).not.toMatch(/top:\s*50%/);
    expect(block).not.toMatch(/translateY\(-50%\)/);
  });
});
