import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import { GET } from "./route";

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function call(method = "GET") {
  return GET(
    new NextRequest("http://localhost:3000/resource/plot.png", { method }),
    { params: Promise.resolve({ path: ["plot.png"] }) }
  );
}

describe("GET /resource/[...path]", () => {
  it("marks a 200 image private-cacheable for a minute", async () => {
    fetchMock.mockResolvedValue(
      new Response("png", {
        status: 200,
        headers: { "Content-Type": "image/png" },
      })
    );

    const res = await call();

    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("image/png");
    expect(res.headers.get("cache-control")).toBe("private, max-age=60");
  });

  it("does not cache error responses", async () => {
    fetchMock.mockResolvedValue(new Response("missing", { status: 404 }));

    const res = await call();

    expect(res.status).toBe(404);
    expect(res.headers.get("cache-control")).toBeNull();
  });

  it("does not add cache headers to HEAD responses", async () => {
    fetchMock.mockResolvedValue(
      new Response(null, {
        status: 200,
        headers: { "Content-Type": "image/png" },
      })
    );

    const res = await call("HEAD");

    expect(res.headers.get("cache-control")).toBeNull();
  });
});
