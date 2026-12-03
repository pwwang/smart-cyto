import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { LogoutButton } from "./logout-button";

const demoUser = { id: "00000000000000000000000000000000", username: "demo_a", role: "user" };

let fetchMock: ReturnType<typeof vi.fn>;
let onLoggedOut: () => void;

beforeEach(() => {
  fetchMock = vi.fn();
  onLoggedOut = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("LogoutButton", () => {
  it("renders the account and a sign-out control", () => {
    render(<LogoutButton user={demoUser} onLoggedOut={onLoggedOut} />);
    expect(screen.getByText("demo_a")).toBeTruthy();
    expect(screen.getByTitle("Sign out")).toBeTruthy();
  });

  it("renders nothing in local mode — there is no account to leave", () => {
    const { container } = render(
      <LogoutButton user={{ ...demoUser, id: "local", username: "local" }} onLoggedOut={onLoggedOut} />
    );
    expect(container.innerHTML).toBe("");
  });

  it("renders nothing without a user", () => {
    const { container } = render(<LogoutButton user={null} onLoggedOut={onLoggedOut} />);
    expect(container.innerHTML).toBe("");
  });

  it("posts to /auth/logout and only then reports success", async () => {
    fetchMock.mockResolvedValue({ ok: true });
    render(<LogoutButton user={demoUser} onLoggedOut={onLoggedOut} />);

    fireEvent.click(screen.getByTitle("Sign out"));

    await waitFor(() => expect(onLoggedOut).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/auth/logout",
      expect.objectContaining({ method: "POST" })
    );
  });

  it("does not report success when the server rejects the logout", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 502 });
    render(<LogoutButton user={demoUser} onLoggedOut={onLoggedOut} />);

    fireEvent.click(screen.getByTitle("Sign out"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    // A token revoked only in the browser would stay valid server-side.
    expect(onLoggedOut).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("still signed in");
  });

  it("reports a network failure rather than silently signing out", async () => {
    fetchMock.mockRejectedValue(new Error("offline"));
    render(<LogoutButton user={demoUser} onLoggedOut={onLoggedOut} />);

    fireEvent.click(screen.getByTitle("Sign out"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(onLoggedOut).not.toHaveBeenCalled();
  });
});
