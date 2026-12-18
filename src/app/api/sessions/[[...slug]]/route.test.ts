import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import { GET, PATCH } from "./route";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function agentUrl(pathname: string) {
  return fetchMock.mock.calls
    .map(([url]) => new URL(String(url)))
    .find((u) => u.pathname === pathname);
}

describe("GET /api/sessions", () => {
  it("forwards the archived filter and keeps fallback threads out of an archived listing", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url));
      if (u.pathname === "/sessions") {
        return jsonResponse([
          {
            thread_id: "t-arch",
            name: "Old analysis",
            created_at: "2026-07-01T00:00:00Z",
            updated_at: "2026-07-02T00:00:00Z",
            archived: true,
          },
        ]);
      }
      if (u.pathname === "/threads/search") {
        return jsonResponse([
          { thread_id: "t-platform", metadata: { name: "Platform only" } },
        ]);
      }
      return jsonResponse({});
    });

    const res = await GET(
      new NextRequest("http://localhost:3000/api/sessions?limit=50&archived=1")
    );

    expect(res.status).toBe(200);
    const body = await res.json();
    const sqlite = agentUrl("/sessions");
    expect(sqlite?.searchParams.get("archived")).toBe("1");
    expect(sqlite?.searchParams.get("limit")).toBe("50");
    expect(body.map((r: { thread_id: string }) => r.thread_id)).toEqual([
      "t-arch",
    ]);
    expect(body[0].archived).toBe(true);
  });

  it("passes no archived filter when the query omits it", async () => {
    fetchMock.mockImplementation(async () => jsonResponse([]));

    await GET(new NextRequest("http://localhost:3000/api/sessions?limit=10"));

    expect(agentUrl("/sessions")?.searchParams.has("archived")).toBe(false);
  });

  it("asks the platform for thread ids only when authenticated", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url));
      if (u.pathname === "/sessions") {
        return jsonResponse([{ thread_id: "t1", updated_at: "2026-07-02T00:00:00Z" }]);
      }
      if (u.pathname === "/threads/search") {
        return jsonResponse([{ thread_id: "t1" }]);
      }
      return jsonResponse({});
    });

    const res = await GET(
      new NextRequest("http://localhost:3000/api/sessions?limit=10", {
        headers: { authorization: "Bearer token" },
      })
    );

    expect(res.status).toBe(200);
    const search = fetchMock.mock.calls.find(
      ([url, init]) =>
        new URL(String(url)).pathname === "/threads/search" &&
        init?.method === "POST"
    );
    const body = JSON.parse(search![1].body);
    expect(body.select).toEqual(["thread_id"]);
  });

  it("omits select when unauthenticated and still backfills platform threads", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const u = new URL(String(url));
      if (u.pathname === "/sessions") {
        return jsonResponse([]);
      }
      if (u.pathname === "/threads/search") {
        return jsonResponse([
          {
            thread_id: "t-platform",
            metadata: { name: "Platform only", graph_id: "main_agent" },
            created_at: "2026-07-01T00:00:00Z",
            updated_at: "2026-07-02T00:00:00Z",
          },
        ]);
      }
      return jsonResponse({});
    });

    const res = await GET(
      new NextRequest("http://localhost:3000/api/sessions?limit=10")
    );

    expect(res.status).toBe(200);
    const search = fetchMock.mock.calls.find(
      ([url, init]) =>
        new URL(String(url)).pathname === "/threads/search" &&
        init?.method === "POST"
    );
    const body = JSON.parse(search![1].body);
    expect(body).not.toHaveProperty("select");

    const rows = await res.json();
    expect(rows).toEqual([
      {
        thread_id: "t-platform",
        name: "Platform only",
        created_at: "2026-07-01T00:00:00Z",
        updated_at: "2026-07-02T00:00:00Z",
        archived: false,
        thread_exists: true,
      },
    ]);
  });
});

describe("PATCH /api/sessions/{id}", () => {
  it("forwards both name and archived to the agent", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ thread_id: "t1", name: "Mine", archived: true })
    );

    const res = await PATCH(
      new NextRequest("http://localhost:3000/api/sessions/t1", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "Mine", archived: true }),
      })
    );

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      thread_id: "t1",
      name: "Mine",
      archived: true,
    });

    const patch = fetchMock.mock.calls.find(
      ([url, init]) =>
        new URL(String(url)).pathname === "/sessions/t1" &&
        init?.method === "PATCH"
    );
    expect(JSON.parse(patch![1].body)).toEqual({
      name: "Mine",
      archived: true,
    });
  });
});
