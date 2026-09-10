import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { GET } from "./route";

const params = (slug: string[]) => ({ params: Promise.resolve({ slug }) });

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  process.env.SC_AGENT_URL = "http://agent.test:8123";
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  delete process.env.SC_AGENT_URL;
  vi.unstubAllGlobals();
});

function respond(body: string, status = 200, contentType = "application/json") {
  return {
    status,
    headers: { get: () => contentType },
    body,
  } as unknown as Response;
}

describe("GET /api/artifacts/[session_id]", () => {
  it("forwards to the agent server and passes the listing through", async () => {
    const listing = [{ name: "8.png", url: "/resource/wdir/8.png" }];
    fetchMock.mockResolvedValue(respond(JSON.stringify(listing)));

    const res = await GET({} as never, params(["sess-1"]));

    expect(fetchMock).toHaveBeenCalledWith("http://agent.test:8123/artifacts/sess-1");
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("application/json");
    expect(await res.json()).toEqual(listing);
  });

  it("preserves a non-200 status from the agent", async () => {
    fetchMock.mockResolvedValue(respond('{"detail": "Session not found"}', 404));

    const res = await GET({} as never, params(["nope"]));

    expect(res.status).toBe(404);
  });

  it("encodes the session id when building the target URL", async () => {
    fetchMock.mockResolvedValue(respond("[]"));

    // A slash inside the id stays encoded — it can't become a path segment
    // the agent would then treat as a nested route.
    await GET({} as never, params(["a b/c"]));

    expect(fetchMock).toHaveBeenCalledWith(
      "http://agent.test:8123/artifacts/a%20b%2Fc"
    );
  });

  it("reports 502 when the agent server is unreachable", async () => {
    fetchMock.mockRejectedValue(new Error("ECONNREFUSED"));

    const res = await GET({} as never, params(["sess-1"]));

    expect(res.status).toBe(502);
  });
});
