import { describe, it, expect, afterEach } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import { EmptyChatState, shouldShowEmptyState } from "./index";

afterEach(cleanup);

const TIP =
  "Tip: describe your dataset or question — for example, 'Load the samples in prepared-data and run QC.'";

describe("EmptyChatState", () => {
  it("renders the logo with alt text", () => {
    render(<EmptyChatState />);
    const logo = screen.getByAltText("Smart-Cyto") as HTMLImageElement;
    expect(logo.getAttribute("src")).toBe("/smart-cyto.png");
  });

  it("renders the tip line", () => {
    render(<EmptyChatState />);
    expect(screen.getByText(TIP)).toBeTruthy();
  });
});

describe("shouldShowEmptyState", () => {
  const cases: Array<[string, ReadonlyArray<unknown> | null | undefined, boolean]> = [
    ["undefined", undefined, true],
    ["null", null, true],
    ["empty", [], true],
    ["one message", [{ id: "m1" }], false],
    ["several messages", [{ id: "m1" }, { id: "m2" }], false],
  ];

  it.each(cases)("%s -> %s", (_label, messages, expected) => {
    expect(shouldShowEmptyState(messages)).toBe(expected);
  });
});
