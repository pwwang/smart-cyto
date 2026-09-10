import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act, waitFor, cleanup } from "@testing-library/react";
import { useArtifacts, mergeArtifacts, type Artifact } from "./use-artifacts";

function artifact(name: string, kind: Artifact["kind"] = "plot"): Artifact {
  return {
    name,
    rel_path: name,
    url: `/resource/wdir/${name}`,
    kind,
    ext: ".png",
    size: 1024,
    mtime: "2026-09-10T12:00:00+00:00",
  };
}

function respond(data: unknown, ok = true) {
  return { ok, status: ok ? 200 : 500, json: async () => data } as Response;
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  cleanup();
});

describe("mergeArtifacts", () => {
  it("keeps what the poll dropped, without duplicating what it returned", () => {
    const merged = mergeArtifacts(
      [artifact("8.png"), artifact("24.png")],
      [artifact("24.png")]
    );
    expect(merged.map((a) => a.name)).toEqual(["24.png", "8.png"]);
  });
});

describe("useArtifacts", () => {
  it("loads the session's artifacts", async () => {
    fetchMock.mockResolvedValue(respond([artifact("8.png", "plot")]));

    const { result } = renderHook(() => useArtifacts("s1"));

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(fetchMock).toHaveBeenCalledWith("/api/artifacts/s1");
    expect(result.current.artifacts.map((a) => a.name)).toEqual(["8.png"]);
    expect(result.current.error).toBeNull();
  });

  it("keeps earlier artifacts when a poll returns fewer", async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue(respond([artifact("8.png"), artifact("24.png")]));

    const { result } = renderHook(() => useArtifacts("s1"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.artifacts.map((a) => a.name)).toEqual([
      "8.png",
      "24.png",
    ]);

    // Mid-run the agent rewrites its object and the listing briefly shrinks —
    // the panel must not blank out.
    fetchMock.mockResolvedValue(respond([artifact("24.png")]));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });

    expect(result.current.artifacts.map((a) => a.name)).toEqual([
      "24.png",
      "8.png",
    ]);
  });

  it("keeps the loaded artifacts and reports the error when a poll fails", async () => {
    fetchMock.mockResolvedValue(respond([artifact("8.png")]));

    const { result } = renderHook(() => useArtifacts("s1"));
    await waitFor(() => expect(result.current.artifacts).toHaveLength(1));

    fetchMock.mockResolvedValue(respond("boom", false));
    act(() => result.current.refresh());

    await waitFor(() => expect(result.current.error).toBeTruthy());
    expect(result.current.artifacts.map((a) => a.name)).toEqual(["8.png"]);
  });

  it("starts a fresh list on session change and drops the old session's late response", async () => {
    let resolveOld!: (r: Response) => void;
    fetchMock.mockImplementationOnce(
      () =>
        new Promise<Response>((resolve) => {
          resolveOld = resolve;
        })
    );

    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useArtifacts(id),
      { initialProps: { id: "s1" } }
    );
    expect(result.current.isLoading).toBe(true);

    fetchMock.mockResolvedValue(respond([artifact("s2.png")]));
    rerender({ id: "s2" });
    await waitFor(() =>
      expect(result.current.artifacts.map((a) => a.name)).toEqual(["s2.png"])
    );

    // s1's response lands after the switch — it must not repopulate the panel.
    await act(async () => {
      resolveOld(respond([artifact("s1.png")]));
    });
    expect(result.current.artifacts.map((a) => a.name)).toEqual(["s2.png"]);
    expect(result.current.isLoading).toBe(false);
  });

  it("clears the list and stops loading for a null session", async () => {
    fetchMock.mockResolvedValue(respond([artifact("8.png")]));

    const { result, rerender } = renderHook(
      ({ id }: { id: string | null }) => useArtifacts(id),
      { initialProps: { id: "s1" as string | null } }
    );
    await waitFor(() => expect(result.current.artifacts).toHaveLength(1));

    rerender({ id: null });
    expect(result.current.artifacts).toEqual([]);
    expect(result.current.isLoading).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1); // never fetched for null
  });
});
