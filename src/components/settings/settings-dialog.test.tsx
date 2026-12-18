import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, within } from "@testing-library/react";
import { SettingsDialog } from "./index";
import { ThemeProvider } from "@/hooks/use-theme";
import { ARTIFACT_PANEL_COLLAPSED_KEY, MODE_STORAGE_KEY, THEME_STORAGE_KEY } from "@/lib/preferences";

beforeEach(() => {
  localStorage.clear();
  document.documentElement.className = "";
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

afterEach(cleanup);

function renderDialog(onClose = vi.fn()) {
  render(
    <ThemeProvider>
      <SettingsDialog onClose={onClose} />
    </ThemeProvider>,
  );
  return { onClose };
}

function dialog() {
  return screen.getByTestId("settings-dialog");
}

describe("SettingsDialog", () => {
  it("lists exactly the three user preferences and nothing server-side", () => {
    renderDialog();

    const panel = dialog();
    expect(within(panel).getByText("Settings")).toBeTruthy();
    expect(within(panel).getByText("Theme")).toBeTruthy();
    expect(within(panel).getByText("Default chat mode")).toBeTruthy();
    expect(within(panel).getByText("Artifacts sidebar")).toBeTruthy();
    expect(within(panel).queryByText(/server|api key|hub|auth|model name|temperature/i)).toBeNull();
  });

  it("shows the defaults when nothing is stored", () => {
    renderDialog();

    const panel = within(dialog());
    expect(panel.getByRole("button", { name: "System" }).getAttribute("aria-pressed")).toBe("true");
    expect(panel.getByRole("button", { name: "Agent" }).getAttribute("aria-pressed")).toBe("true");
    expect(panel.getByRole("button", { name: "Open" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("picking Dark persists the theme and applies the dark class immediately", () => {
    renderDialog();

    fireEvent.click(within(dialog()).getByRole("button", { name: "Dark" }));

    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("picking a chat mode persists it and shows it active when reopened", () => {
    const first = renderDialog();
    fireEvent.click(within(dialog()).getByRole("button", { name: "Plan" }));
    expect(localStorage.getItem(MODE_STORAGE_KEY)).toBe("plan");
    first.onClose();

    cleanup();
    renderDialog();
    expect(within(dialog()).getByRole("button", { name: "Plan" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("picking Collapsed persists the artifact panel start state", () => {
    renderDialog();

    fireEvent.click(within(dialog()).getByRole("button", { name: "Collapsed" }));

    expect(localStorage.getItem(ARTIFACT_PANEL_COLLAPSED_KEY)).toBe("1");
  });

  it("closes on Escape, the backdrop and Done", () => {
    const first = renderDialog();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(first.onClose).toHaveBeenCalledTimes(1);

    cleanup();
    const second = renderDialog();
    fireEvent.click(dialog().parentElement as HTMLElement);
    expect(second.onClose).toHaveBeenCalledTimes(1);

    cleanup();
    const third = renderDialog();
    fireEvent.click(within(dialog()).getByRole("button", { name: "Done" }));
    expect(third.onClose).toHaveBeenCalledTimes(1);
  });

  it("focuses the dialog on open", () => {
    renderDialog();
    expect(document.activeElement).toBe(dialog());
  });
});
