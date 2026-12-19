import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, within } from "@testing-library/react";
import { AccountFooter } from "./account-footer";

const demoUser = { id: "00000000000000000000000000000000", username: "demo_a", role: "user" };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("AccountFooter", () => {
  it("opens the settings dialog with the three settings from the gear", () => {
    render(<AccountFooter user={demoUser} onLoggedOut={vi.fn()} />);

    expect(screen.queryByTestId("settings-dialog")).toBeNull();
    fireEvent.click(screen.getByTestId("settings-button"));

    const dialog = within(screen.getByTestId("settings-dialog"));
    expect(dialog.getByText("Settings")).toBeTruthy();
    expect(dialog.getByText("Theme")).toBeTruthy();
    expect(dialog.getByText("Default chat mode")).toBeTruthy();
    expect(dialog.getByText("Artifacts sidebar")).toBeTruthy();
  });

  it("keeps the account and sign-out control beside the gear", () => {
    render(<AccountFooter user={demoUser} onLoggedOut={vi.fn()} />);

    expect(screen.getByText("demo_a")).toBeTruthy();
    expect(screen.getByTitle("Sign out")).toBeTruthy();
    expect(screen.getByTestId("settings-button")).toBeTruthy();
  });

  it("shows the settings gear in local mode without an account", () => {
    render(<AccountFooter user={null} onLoggedOut={vi.fn()} />);

    expect(screen.queryByText("Sign out")).toBeNull();
    fireEvent.click(screen.getByTestId("settings-button"));
    expect(screen.getByTestId("settings-dialog")).toBeTruthy();
  });
});
