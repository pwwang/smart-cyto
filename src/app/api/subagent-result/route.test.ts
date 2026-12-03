import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { POST } from "./route";

const THREAD_ID = "01a23c91-0c10-7791-b60a-97917c0c05b4";
const GRAPH_ID = "insights_agent";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function req(body: unknown, headers: Record<string, string> = {}) {
  return {
    json: async () => body,
    headers: new Headers(headers),
  } as never;
}

const isPost = (init?: RequestInit) => init?.method === "POST";
const postCalls = () => fetchMock.mock.calls.filter(([, init]) => isPost(init));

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

describe("POST /api/subagent-result", () => {
  it("returns messages without registering the thread when state is 200", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        values: { messages: [{ id: "m1", type: "human", content: "hi" }] },
      })
    );

    const res = await POST(req({ thread_id: THREAD_ID, graph_id: GRAPH_ID }));

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      messages: [{ id: "m1", role: "user", content: "hi" }],
    });
    expect(postCalls()).toHaveLength(0);
  });

  it("registers the thread with its graph id and returns the retried state on 404", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(
        jsonResponse({
          values: {
            messages: [
              { id: "m1", type: "human", content: "analyse" },
              { id: "m2", type: "ai", content: "done" },
            ],
          },
        })
      );

    const res = await POST(
      req(
        { thread_id: THREAD_ID, graph_id: GRAPH_ID },
        { authorization: "Bearer token-abc" }
      )
    );

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      messages: [
        { id: "m1", role: "user", content: "analyse" },
        {
          id: "m2",
          role: "assistant",
          content: "done",
          toolCalls: [],
        },
      ],
    });

    const posts = postCalls();
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe("http://agent.test:8123/threads");
    expect(JSON.parse(posts[0][1].body)).toEqual({
      thread_id: THREAD_ID,
      metadata: { graph_id: GRAPH_ID },
    });
    expect(posts[0][1].headers).toMatchObject({
      authorization: "Bearer token-abc",
    });
  });

  it("returns the original 502 when registration fails", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ detail: "boom" }, 500));

    const res = await POST(req({ thread_id: THREAD_ID, graph_id: GRAPH_ID }));

    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({
      error: "Failed to fetch subagent thread state (404)",
    });
  });

  it("reports an unavailable transcript when the heal yields no messages", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ values: { messages: [] } }));

    const res = await POST(req({ thread_id: THREAD_ID, graph_id: GRAPH_ID }));

    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({
      error: "Subagent transcript unavailable",
    });
  });

  it("passes a 401 through without registering", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: "Unauthorized" }, 401)
    );

    const res = await POST(req({ thread_id: THREAD_ID, graph_id: GRAPH_ID }));

    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({
      error: "Failed to fetch subagent thread state (401)",
    });
    expect(postCalls()).toHaveLength(0);
  });

  it("does not register when no graph id is supplied", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Not found" }, 404));

    const res = await POST(req({ thread_id: THREAD_ID }));

    expect(res.status).toBe(502);
    expect(postCalls()).toHaveLength(0);
  });
});
