import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import { fetchThreadState, GET, resetStateCacheForTests } from "./route";

const THREAD_ID = "aa64a4e8-da29-4079-bdbf-f7c388e42454";
const AUTH = { authorization: "Bearer token-abc" };

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const isStateCall = (url: unknown) => String(url).endsWith("/state");
const isPost = (init?: RequestInit) => init?.method === "POST";

/** Every request as `METHOD /path`, in call order. */
const callSequence = () =>
  fetchMock.mock.calls.map(([url, init]) => {
    const method = (init?.method as string) || "GET";
    return `${method} ${new URL(String(url)).pathname}`;
  });

const STATE = `/threads/${THREAD_ID}/state`;
const SESSION = `/sessions/${THREAD_ID}`;

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  resetStateCacheForTests();
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchThreadState", () => {
  it("registers the thread and returns the retried state on 404", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(
        jsonResponse({ values: { messages: [{ type: "human", content: "hi" }] } })
      );

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      values: { messages: [{ type: "human", content: "hi" }] },
    });

    const posts = fetchMock.mock.calls.filter(([, init]) => isPost(init));
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({ thread_id: THREAD_ID });
    expect(posts[0][1].headers).toMatchObject(AUTH);
    expect(fetchMock.mock.calls.filter(([url]) => isStateCall(url))).toHaveLength(2);
  });

  it("retries only once and returns 404 when the retry also fails", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404));

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(404);
    expect(fetchMock.mock.calls.filter(([url]) => isStateCall(url))).toHaveLength(2);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("does not register the thread when the first call succeeds", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ values: { messages: [] } }));

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.filter(([, init]) => isPost(init))).toHaveLength(0);
  });

  it("does not register the thread on 401", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "Unauthorized" }, 401));

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(401);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.filter(([, init]) => isPost(init))).toHaveLength(0);
  });

  it("returns 404 without registering when no session row exists", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404));

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(404);
    expect(callSequence()).toEqual([`GET ${STATE}`, `GET ${SESSION}`]);
    expect(fetchMock.mock.calls.filter(([, init]) => isPost(init))).toHaveLength(0);
  });

  it("registers a real session and returns the healed state", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(
        jsonResponse({ values: { messages: [{ type: "human", content: "hi" }] } })
      );

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      values: { messages: [{ type: "human", content: "hi" }] },
    });
    expect(callSequence()).toEqual([
      `GET ${STATE}`,
      `GET ${SESSION}`,
      `POST /threads`,
      `GET ${STATE}`,
    ]);
  });

  it("returns the original 404 when registration fails", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Session not found" }, 404))
      .mockResolvedValueOnce(jsonResponse({ thread_id: THREAD_ID }))
      .mockResolvedValueOnce(jsonResponse({ detail: "boom" }, 500));

    const res = await fetchThreadState(THREAD_ID, AUTH);

    expect(res.status).toBe(404);
    expect(fetchMock.mock.calls.filter(([url]) => isStateCall(url))).toHaveLength(1);
  });
});

function stateRequest(query = "") {
  return new NextRequest(
    `http://localhost:3000/api/sessions/${THREAD_ID}/state${query}`,
    { headers: AUTH }
  );
}

describe("GET /api/sessions/{id}/state checkpoint fallback & paging", () => {
  it("falls back to the newest checkpoint carrying messages and flags stale/summarized", async () => {
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const u = new URL(String(url));
      if (u.pathname === STATE) {
        return jsonResponse({
          values: {
            _summarization_event: { cutoff_index: 184, file_path: "/missing.md" },
            async_tasks: { t1: { status: "success" } },
          },
          checkpoint_id: "cp-newest",
        });
      }
      if (u.pathname === `/threads/${THREAD_ID}/history` && init?.method === "POST") {
        return jsonResponse([
          { values: {}, checkpoint_id: "cp-newest" },
          {
            values: {
              messages: [
                { id: "m1", type: "human", content: "hello" },
                { id: "m2", type: "ai", content: "world" },
              ],
            },
            checkpoint_id: "cp-older",
          },
        ]);
      }
      return jsonResponse({ detail: "not found" }, 404);
    });

    const res = await GET(stateRequest());
    expect(res.status).toBe(200);
    const body = await res.json();

    expect(body.messages).toEqual([
      { id: "m1", role: "user", content: "hello" },
      { id: "m2", role: "assistant", content: "world", toolCalls: [] },
    ]);
    expect(body.async_tasks).toEqual({ t1: { status: "success" } });
    expect(body.stale).toBe(true);
    expect(body.summarized).toBe(true);
    expect(body.truncated).toBe(true);
    expect(body.has_more).toBe(false);
    expect(body.next_before).toBeNull();
  });

  it("repairs missing graph_id metadata when newest state and history are both empty", async () => {
    let patched = false;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const u = new URL(String(url));
      if (u.pathname === STATE) {
        if (!patched) {
          return jsonResponse({ values: {}, checkpoint_id: null });
        }
        return jsonResponse({
          values: {
            messages: [{ id: "m1", type: "human", content: "recovered" }],
            _summarization_event: { cutoff_index: 10 },
          },
          checkpoint_id: "cp-1",
        });
      }
      if (u.pathname === `/threads/${THREAD_ID}/history`) {
        return jsonResponse([]);
      }
      if (u.pathname === `/threads/${THREAD_ID}` && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body));
        expect(body).toEqual({ metadata: { graph_id: "main_agent" } });
        patched = true;
        return jsonResponse({ thread_id: THREAD_ID, metadata: body.metadata });
      }
      return jsonResponse({ detail: "not found" }, 404);
    });

    const res = await GET(stateRequest());
    expect(res.status).toBe(200);
    const body = await res.json();

    expect(patched).toBe(true);
    expect(body.messages).toEqual([
      { id: "m1", role: "user", content: "recovered" },
    ]);
    expect(body.summarized).toBe(true);
    expect(body.truncated).toBe(true);
  });

  it("forwards limit and before and returns newest-first pages with next_before and has_more", async () => {
    const allMsgs = [
      { id: "m1", type: "human", content: "one" },
      { id: "m2", type: "ai", content: "two" },
      { id: "m3", type: "human", content: "three" },
      { id: "m4", type: "ai", content: "four" },
      { id: "m5", type: "human", content: "five" },
    ];
    const requestedUrls: string[] = [];
    fetchMock.mockImplementation(async (url: string) => {
      if (new URL(String(url)).pathname.endsWith("/state")) {
        requestedUrls.push(String(url));
      }
      return jsonResponse({
        values: { messages: allMsgs, async_tasks: {} },
        checkpoint_id: "cp-latest",
      });
    });

    // Page 1: newest 2 messages (oldest-first within the page)
    const res1 = await GET(stateRequest("?limit=2"));
    expect(res1.status).toBe(200);
    const page1 = await res1.json();
    expect(requestedUrls[0]).toContain("limit=2");
    expect(page1.messages.map((m: { id: string }) => m.id)).toEqual(["m4", "m5"]);
    expect(page1.has_more).toBe(true);
    expect(page1.next_before).toBeTruthy();

    // Page 2: next older 2 messages using cursor
    const res2 = await GET(
      stateRequest(`?limit=2&before=${encodeURIComponent(page1.next_before)}`)
    );
    expect(res2.status).toBe(200);
    const page2 = await res2.json();
    expect(requestedUrls[1]).toContain("limit=2");
    expect(requestedUrls[1]).toContain(`before=${encodeURIComponent(page1.next_before)}`);
    expect(page2.messages.map((m: { id: string }) => m.id)).toEqual(["m2", "m3"]);
    expect(page2.has_more).toBe(true);
    expect(page2.next_before).toBeTruthy();

    // Page 3: final oldest message
    const res3 = await GET(
      stateRequest(`?limit=2&before=${encodeURIComponent(page2.next_before)}`)
    );
    expect(res3.status).toBe(200);
    const page3 = await res3.json();
    expect(page3.messages.map((m: { id: string }) => m.id)).toEqual(["m1"]);
    expect(page3.has_more).toBe(false);
    expect(page3.next_before).toBeNull();
  });

  it("includes session-wide user_messages independent of limit/before with whitespace collapsed and 300-char cap", async () => {
    const longPrompt = "A".repeat(340);
    const allMsgs = [
      { id: "u1", type: "human", content: "  First\n\tprompt   with   spaces  " },
      { id: "a1", type: "ai", content: "reply 1" },
      { id: "u2", type: "human", content: longPrompt },
      { id: "a2", type: "ai", content: "reply 2" },
      { id: "u3", type: "human", content: "Third prompt" },
      { id: "a3", type: "ai", content: "reply 3" },
    ];
    fetchMock.mockImplementation(async () =>
      jsonResponse({
        values: { messages: allMsgs, async_tasks: {} },
        checkpoint_id: "cp-latest",
      })
    );

    // Request only the newest 2 messages (u3, a3)
    const res1 = await GET(stateRequest("?limit=2"));
    expect(res1.status).toBe(200);
    const page1 = await res1.json();
    expect(page1.messages.map((m: { id: string }) => m.id)).toEqual(["u3", "a3"]);
    expect(page1.user_messages).toEqual([
      { id: "u1", text: "First prompt with spaces" },
      { id: "u2", text: `${"A".repeat(299)}…` },
      { id: "u3", text: "Third prompt" },
    ]);
    expect(page1.user_messages[1].text).toHaveLength(300);

    // Request an older page with before=u3&limit=2: user_messages is still the full index of 3
    const res2 = await GET(stateRequest("?limit=2&before=u3"));
    expect(res2.status).toBe(200);
    const page2 = await res2.json();
    expect(page2.messages.map((m: { id: string }) => m.id)).toEqual(["u2", "a2"]);
    expect(page2.user_messages).toEqual(page1.user_messages);
  });

  it("always emits user_messages as an empty array when there are no user messages", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        values: {
          messages: [{ id: "a1", type: "ai", content: "hello" }],
          async_tasks: {},
        },
        checkpoint_id: "cp-1",
      })
    );

    const res = await GET(stateRequest("?limit=10"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.user_messages).toEqual([]);
  });
});
