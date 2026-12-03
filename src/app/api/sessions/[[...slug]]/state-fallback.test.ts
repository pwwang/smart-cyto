import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fetchThreadState } from "./route";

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
