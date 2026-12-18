import { describe, it, expect, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, act } from "@testing-library/react";
import { SmartCytoLayout } from "./index";
import { writePreference } from "@/lib/preferences";

beforeEach(() => localStorage.clear());
afterEach(cleanup);

function renderLayout() {
  render(
    <SmartCytoLayout
      chatContent={<div>chat</div>}
      sidebarContent={<div data-testid="sessions">sessions</div>}
      sidebarBottom={<div data-testid="monitor">monitor</div>}
      sidebarFooter={<div data-testid="footer">footer</div>}
      artifactContent={<div>artifacts</div>}
    />
  );
}

describe("SmartCytoLayout sidebar stack", () => {
  it("renders the sidebar content node", () => {
    renderLayout();
    expect(screen.getByTestId("sessions")).toBeTruthy();
  });

  it("clips the sidebar content instead of scrolling it", () => {
    renderLayout();
    const sessions = screen.getByTestId("sessions");

    expect(sessions.closest(".overflow-hidden")).toBeTruthy();
    expect(sessions.closest(".overflow-y-auto")).toBeNull();
  });

  it("keeps the pinned bottom slot outside the clipping content box", () => {
    renderLayout();
    const sessions = screen.getByTestId("sessions");
    const monitor = screen.getByTestId("monitor");
    const footer = screen.getByTestId("footer");

    expect(sessions.closest(".overflow-hidden")).toBeTruthy();
    expect(monitor.closest(".overflow-hidden")).toBeNull();

    // Pinned after the list, before the footer.
    expect(
      sessions.compareDocumentPosition(monitor) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      monitor.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });
});

describe("SmartCytoLayout resize handles", () => {
  it("exposes a vertical separator on each expanded sidebar", () => {
    renderLayout();

    const left = screen.getByRole("separator", {
      name: "Resize sessions sidebar",
    });
    const right = screen.getByRole("separator", {
      name: "Resize artifacts sidebar",
    });
    expect(left.getAttribute("aria-orientation")).toBe("vertical");
    expect(right.getAttribute("aria-orientation")).toBe("vertical");
  });

  it("drops the right handle when the artifact panel is collapsed", () => {
    renderLayout();

    fireEvent.click(screen.getByRole("button", { name: "Hide artifacts" }));

    expect(
      screen.queryByRole("separator", { name: "Resize artifacts sidebar" })
    ).toBeNull();
    expect(screen.getByRole("button", { name: "Show artifacts" })).toBeTruthy();
  });

  it("starts collapsed from the persisted choice, with no right handle", () => {
    localStorage.setItem("smart-cyto:artifact-panel-collapsed", "1");
    renderLayout();

    expect(
      screen.queryByRole("separator", { name: "Resize artifacts sidebar" })
    ).toBeNull();
    expect(screen.getByRole("button", { name: "Show artifacts" })).toBeTruthy();
  });

  it("follows a collapse written by the settings dialog while mounted", () => {
    renderLayout();
    expect(screen.getByRole("button", { name: "Hide artifacts" })).toBeTruthy();

    act(() => writePreference("smart-cyto:artifact-panel-collapsed", "1"));

    expect(screen.getByRole("button", { name: "Show artifacts" })).toBeTruthy();
  });
});
