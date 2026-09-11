import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { GET } from "./route";

const params = (slug: string[]) => ({ params: Promise.resolve({ slug }) });
const req = (search = "") => ({ nextUrl: { search } }) as never;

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

    const res = await GET(req(), params(["sess-1"]));

    expect(fetchMock).toHaveBeenCalledWith("http://agent.test:8123/artifacts/sess-1");
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("application/json");
    expect(await res.json()).toEqual(listing);
  });

  it("preserves a non-200 status from the agent", async () => {
    fetchMock.mockResolvedValue(respond('{"detail": "Session not found"}', 404));

    const res = await GET(req(), params(["nope"]));

    expect(res.status).toBe(404);
  });

  it("encodes the session id when building the target URL", async () => {
    fetchMock.mockResolvedValue(respond("[]"));

    // A slash inside the id stays encoded — it can't become a path segment
    // the agent would then treat as a nested route.
    await GET(req(), params(["a b/c"]));

    expect(fetchMock).toHaveBeenCalledWith(
      "http://agent.test:8123/artifacts/a%20b%2Fc"
    );
  });

  it("reports 502 when the agent server is unreachable", async () => {
    fetchMock.mockRejectedValue(new Error("ECONNREFUSED"));

    const res = await GET(req(), params(["sess-1"]));

    expect(res.status).toBe(502);
  });
});

describe("GET /api/artifacts/[session_id]/preview", () => {
  it("carries the ?path= query through to the agent", async () => {
    fetchMock.mockResolvedValue(respond('{"previewable": true}'));

    const res = await GET(
      req("?path=samples.tsv"),
      params(["sess-1", "preview"])
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "http://agent.test:8123/artifacts/sess-1/preview?path=samples.tsv"
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ previewable: true });
  });

  it("forwards an encoded traversal attempt rather than decoding it here", async () => {
    fetchMock.mockResolvedValue(respond('{"detail": "Invalid path"}', 400));

    const res = await GET(
      req("?path=..%2F..%2Fetc%2Fpasswd"),
      params(["sess-1", "preview"])
    );

    // The agent owns the refusal — the proxy does not sanitize the path.
    expect(fetchMock).toHaveBeenCalledWith(
      "http://agent.test:8123/artifacts/sess-1/preview?path=..%2F..%2Fetc%2Fpasswd"
    );
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ detail: "Invalid path" });
  });

  it("passes a 404 for a missing artifact through", async () => {
    fetchMock.mockResolvedValue(respond('{"detail": "Artifact not found"}', 404));

    const res = await GET(
      req("?path=nope.csv"),
      params(["sess-1", "preview"])
    );

    expect(res.status).toBe(404);
  });

  it("reports 502 when the agent server is unreachable", async () => {
    fetchMock.mockRejectedValue(new Error("ECONNREFUSED"));

    const res = await GET(req("?path=x.txt"), params(["sess-1", "preview"]));

    expect(res.status).toBe(502);
  });
});
