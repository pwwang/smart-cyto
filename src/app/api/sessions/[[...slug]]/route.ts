import { createHash } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

/**
 * Convert a LangChain-format message (from LangGraph checkpoint state) to
 * AG-UI format suitable for CopilotChat display.
 */
function langChainToAGUIMessage(msg: Record<string, unknown>): Record<string, unknown> {
  let content = "";
  if (typeof msg.content === "string") {
    content = msg.content;
  } else if (Array.isArray(msg.content)) {
    content = (msg.content as Array<Record<string, unknown>>)
      .filter((c) => c.type === "text")
      .map((c) => String(c.text ?? ""))
      .join("");
  }

  const base = { id: msg.id as string, content };

  switch (msg.type) {
    case "human":
      return { ...base, role: "user" };
    case "ai":
      return {
        ...base,
        role: "assistant",
        toolCalls: ((msg.tool_calls as Array<Record<string, unknown>>) || []).map(
          (tc) => ({
            id: tc.id,
            type: "function",
            function: {
              name: tc.name,
              arguments:
                typeof tc.args === "string"
                  ? tc.args
                  : JSON.stringify(tc.args),
            },
          })
        ),
      };
    case "system":
      return { ...base, role: "system" };
    case "tool":
      return {
        ...base,
        role: "tool",
        toolCallId: msg.tool_call_id as string,
      };
    default:
      return { ...base, role: "user" };
  }
}

/**
 * Session CRUD backed by the SQLite checkpointer's sessions table.
 *
 * The LangGraph Platform's /threads endpoints store metadata in an in-memory
 * store that can lose data on restart.  We now persist session metadata in the
 * same SQLite database as the checkpointer, exposed via a custom FastAPI app
 * mounted at /sessions on the agent server.
 *
 * Mapping:
 *   GET    /api/sessions                  -> GET  /sessions           (SQLite, primary)
 *                                          + POST /threads/search     (platform, fallback)
 *   POST   /api/sessions                  -> POST /sessions + POST /threads
 *   GET    /api/sessions/[id]             -> GET  /sessions/[id]      (SQLite)
 *   GET    /api/sessions/[id]/state       -> GET  /threads/[id]/state (platform — checkpointer)
 *   PATCH  /api/sessions/[id]             -> PATCH /sessions/[id]     (SQLite)
 *   DELETE /api/sessions/[id]             -> DELETE /sessions/[id] + DELETE /threads/[id]
 */

async function proxyToAgent(
  path: string,
  options: RequestInit = {},
  authHeaders: Record<string, string> = {}
) {
  const url = `${getAgentUrl()}${path}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders,
      ...options.headers,
    },
  });
  return res;
}

/**
 * Fetch a thread's state, repairing a missing dev-server registry entry.
 *
 * The LangGraph dev server's thread registry is process-local, so a thread
 * seeded or created by another server (or before a restart) can have
 * checkpoints in the shared SQLite store with no registry entry. Its
 * `/threads/{id}/state` then answers 404 even though the transcript exists.
 * `POST /threads` with the same id registers it — checkpoints are untouched —
 * so retry the state call exactly once.
 *
 * A 404 alone does not mean the thread exists: `POST /threads` would happily
 * conjure a registry entry for an id that never had a session, turning an
 * unknown id into an empty 200 transcript. So register only after
 * `GET /sessions/{id}` confirms a real session row. Only a 404 from the state
 * call triggers any of this; any other failure (and a failed probe, POST or
 * retry) is returned as-is.
 */
export async function fetchThreadState(
  threadId: string,
  authHeaders: Record<string, string> = {},
  query = ""
): Promise<Response> {
  const path = `/threads/${threadId}/state${query}`;
  const first = await proxyToAgent(path, {}, authHeaders);
  if (first.status !== 404) return first;

  const session = await proxyToAgent(`/sessions/${threadId}`, {}, authHeaders);
  if (!session.ok) return first;

  const registered = await proxyToAgent(
    "/threads",
    {
      method: "POST",
      body: JSON.stringify({ thread_id: threadId }),
    },
    authHeaders
  );
  if (!registered.ok) return first;

  const retry = await proxyToAgent(path, {}, authHeaders);
  return retry.ok ? retry : first;
}

const DEFAULT_PAGE_LIMIT = 30;
const MAX_PAGE_LIMIT = 500;

// Short-lived cache of serialized state responses. A cached entry is served
// only after the cheap SQLite session probe reports the same `updated_at`,
// so a changed thread (new message, rename, archive) is never stale.
const STATE_CACHE_TTL_MS = 10 * 60 * 1000;
const STATE_CACHE_MAX_ENTRIES = 60;

interface StateCacheEntry {
  body: string;
  updatedAt: string;
  expiresAt: number;
}

const stateCache = new Map<string, StateCacheEntry>();

/** Clear cached state responses (tests). */
export function resetStateCacheForTests() {
  stateCache.clear();
}

function authCacheHash(authHeaders: Record<string, string>): string {
  return createHash("sha256")
    .update(`${authHeaders.authorization ?? ""}\n${authHeaders.cookie ?? ""}`)
    .digest("hex");
}

async function probeSessionUpdatedAt(
  threadId: string,
  authHeaders: Record<string, string>
): Promise<string | null> {
  try {
    const res = await proxyToAgent(`/sessions/${threadId}`, {}, authHeaders);
    if (!res.ok) return null;
    const session = (await res.json()) as Record<string, unknown>;
    return typeof session?.updated_at === "string" ? session.updated_at : null;
  } catch {
    return null;
  }
}

function storeStateCacheEntry(key: string, entry: StateCacheEntry) {
  stateCache.delete(key);
  stateCache.set(key, entry);
  while (stateCache.size > STATE_CACHE_MAX_ENTRIES) {
    const oldest = stateCache.keys().next().value;
    if (oldest === undefined) break;
    stateCache.delete(oldest);
  }
}
const USER_MESSAGE_TEXT_MAX = 300;
const HISTORY_BATCH = 20;
const MAX_HISTORY_CHECKPOINTS = 400;
const HISTORY_BUDGET_MS = 10_000;

function extractUserMessages(
  allMessages: Array<Record<string, unknown>>
): Array<{ id: string; text: string }> {
  return allMessages
    .filter((m) => m.role === "user")
    .map((m) => {
      const collapsed = String(m.content ?? "")
        .replace(/\s+/g, " ")
        .trim();
      const text =
        collapsed.length > USER_MESSAGE_TEXT_MAX
          ? `${collapsed.slice(0, USER_MESSAGE_TEXT_MAX - 1)}…`
          : collapsed;
      return { id: typeof m.id === "string" ? m.id : "", text };
    });
}

function extractRawMessages(state: Record<string, unknown> | null | undefined): Array<Record<string, unknown>> {
  const values = state?.values as Record<string, unknown> | undefined;
  return Array.isArray(values?.messages) ? (values.messages as Array<Record<string, unknown>>) : [];
}

function checkpointIdOf(state: Record<string, unknown> | null | undefined): string | null {
  const cp = state?.checkpoint as Record<string, unknown> | undefined;
  const id = cp?.checkpoint_id ?? state?.checkpoint_id;
  return typeof id === "string" && id ? id : null;
}

/**
 * Walk LangGraph thread history backwards (bounded by checkpoint count and
 * wall-clock budget) to find the newest checkpoint that carries messages.
 */
async function findNewestCheckpointWithMessages(
  threadId: string,
  authHeaders: Record<string, string>
): Promise<{
  checkpoint: Record<string, unknown> | null;
  scanned: number;
  exhausted: boolean;
  summarized: boolean;
}> {
  let scanned = 0;
  let beforeId: string | null = null;
  let summarized = false;
  const deadline = Date.now() + HISTORY_BUDGET_MS;

  while (scanned < MAX_HISTORY_CHECKPOINTS && Date.now() < deadline) {
    const remaining = MAX_HISTORY_CHECKPOINTS - scanned;
    const batchLimit = Math.min(HISTORY_BATCH, remaining);
    const body: Record<string, unknown> = { limit: batchLimit };
    if (beforeId) body.before = { checkpoint_id: beforeId };

    const histRes = await proxyToAgent(
      `/threads/${threadId}/history`,
      { method: "POST", body: JSON.stringify(body) },
      authHeaders
    );
    if (!histRes.ok) {
      return { checkpoint: null, scanned, exhausted: false, summarized };
    }

    const batch = (await histRes.json().catch(() => [])) as Array<Record<string, unknown>>;
    if (!Array.isArray(batch) || batch.length === 0) {
      return { checkpoint: null, scanned, exhausted: false, summarized };
    }

    for (const cp of batch) {
      scanned += 1;
      const vals = cp?.values as Record<string, unknown> | undefined;
      if (vals?._summarization_event) summarized = true;
      if (extractRawMessages(cp).length > 0) {
        return { checkpoint: cp, scanned, exhausted: false, summarized };
      }
    }

    if (batch.length < batchLimit) {
      return { checkpoint: null, scanned, exhausted: false, summarized };
    }

    const lastId = checkpointIdOf(batch[batch.length - 1]);
    if (!lastId || lastId === beforeId) {
      return { checkpoint: null, scanned, exhausted: false, summarized };
    }
    beforeId = lastId;
  }

  return { checkpoint: null, scanned, exhausted: scanned > 0, summarized };
}

/**
 * Slice chronological messages newest-first using an opaque `before` cursor.
 * Returns messages oldest-first within the page so the client can prepend.
 */
function paginateMessages(
  allMessages: Array<Record<string, unknown>>,
  limit: number,
  before: string | null
): {
  messages: Array<Record<string, unknown>>;
  next_before: string | null;
  has_more: boolean;
} {
  let endIdx = allMessages.length;
  if (before) {
    if (before.startsWith("idx:")) {
      const parsed = Number.parseInt(before.slice(4), 10);
      endIdx = Number.isFinite(parsed)
        ? Math.max(0, Math.min(allMessages.length, parsed))
        : 0;
    } else {
      const found = allMessages.findIndex((m) => m.id === before);
      if (found === -1) {
        return { messages: [], next_before: null, has_more: false };
      }
      endIdx = found;
    }
  }

  const startIdx = Math.max(0, endIdx - limit);
  const page = allMessages.slice(startIdx, endIdx);
  const has_more = startIdx > 0;
  const oldestId = page[0]?.id;
  const next_before = has_more
    ? typeof oldestId === "string" && oldestId
      ? oldestId
      : `idx:${startIdx}`
    : null;

  return { messages: page, next_before, has_more };
}

/** Extract a clean session object from a LangGraph thread */
function threadToSession(thread: Record<string, unknown>) {
  const metadata = (thread.metadata as Record<string, unknown>) || {};
  return {
    thread_id: thread.thread_id as string,
    name: (metadata.name as string) || null,
    created_at: thread.created_at as string,
    updated_at: thread.updated_at as string,
    // Platform-only threads predate the archived flag; they are unarchived.
    archived: false,
  };
}

export async function GET(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const searchParams = req.nextUrl.searchParams;

    if (slug) {
      // GET /api/sessions/{id}/state -> GET /threads/{id}/state
      if (slug.endsWith("/state")) {
        const threadId = slug.replace("/state", "");
        const rawLimit = Number.parseInt(searchParams.get("limit") ?? "", 10);
        const limit =
          Number.isFinite(rawLimit) && rawLimit > 0
            ? Math.min(rawLimit, MAX_PAGE_LIMIT)
            : DEFAULT_PAGE_LIMIT;
        const before = searchParams.get("before");

        const cacheKey = `${threadId}|${limit}|${before ?? ""}|${authCacheHash(
          authHeaders
        )}`;
        const cached = stateCache.get(cacheKey);
        if (cached) {
          if (cached.expiresAt > Date.now()) {
            const updatedAt = await probeSessionUpdatedAt(threadId, authHeaders);
            if (updatedAt !== null && updatedAt === cached.updatedAt) {
              return new NextResponse(cached.body, {
                status: 200,
                headers: { "Content-Type": "application/json" },
              });
            }
            if (updatedAt === null) {
              // Probe failed — bypass the cache and don't trust the entry.
              stateCache.delete(cacheKey);
            }
          } else {
            stateCache.delete(cacheKey);
          }
        }

        const forwardParams = new URLSearchParams();
        if (searchParams.has("limit")) forwardParams.set("limit", String(limit));
        if (before) forwardParams.set("before", before);
        const query = forwardParams.toString() ? `?${forwardParams.toString()}` : "";

        const stateRes = await fetchThreadState(threadId, authHeaders, query);
        if (!stateRes.ok) {
          return NextResponse.json(
            { error: "Failed to fetch thread state" },
            { status: stateRes.status }
          );
        }

        let state = (await stateRes.json()) as Record<string, unknown>;
        let values = (state?.values as Record<string, unknown>) ?? {};
        let rawMessages = extractRawMessages(state);
        let asyncTasks = (values.async_tasks as Record<string, unknown>) ?? {};
        let stale = Boolean(state?.stale);
        let summarized = Boolean(state?.summarized || values._summarization_event);

        if (rawMessages.length === 0) {
          let fallback = await findNewestCheckpointWithMessages(threadId, authHeaders);
          if (fallback.summarized) summarized = true;

          // A dev-server thread re-registered without `graph_id` metadata
          // returns an empty snapshot and empty history even though checkpoints
          // exist on disk. Bind `main_agent` once and re-read.
          if (
            !fallback.checkpoint &&
            fallback.scanned === 0 &&
            !checkpointIdOf(state)
          ) {
            const patchRes = await proxyToAgent(
              `/threads/${threadId}`,
              {
                method: "PATCH",
                body: JSON.stringify({ metadata: { graph_id: "main_agent" } }),
              },
              authHeaders
            ).catch(() => null);
            if (patchRes?.ok) {
              const retried = await proxyToAgent(
                `/threads/${threadId}/state${query}`,
                {},
                authHeaders
              ).catch(() => null);
              if (retried?.ok) {
                state = (await retried.json()) as Record<string, unknown>;
                values = (state?.values as Record<string, unknown>) ?? {};
                rawMessages = extractRawMessages(state);
                if (values.async_tasks && Object.keys(asyncTasks).length === 0) {
                  asyncTasks = values.async_tasks as Record<string, unknown>;
                }
                if (values._summarization_event) summarized = true;
                if (rawMessages.length === 0) {
                  fallback = await findNewestCheckpointWithMessages(threadId, authHeaders);
                  if (fallback.summarized) summarized = true;
                }
              }
            }
          }

          if (rawMessages.length === 0) {
            if (fallback.checkpoint) {
              rawMessages = extractRawMessages(fallback.checkpoint);
              const fbVals = (fallback.checkpoint.values as Record<string, unknown>) ?? {};
              if (fbVals.async_tasks && Object.keys(asyncTasks).length === 0) {
                asyncTasks = fbVals.async_tasks as Record<string, unknown>;
              }
              stale = true;
            } else if (fallback.exhausted) {
              stale = true;
            }
          }
        }

        const allMessages = rawMessages
          .filter((m) => m.type !== "system")
          .map(langChainToAGUIMessage);

        // Session-wide user prompt index (oldest first). Note: on the
        // `hasUpstreamPaging` branch below, `allMessages` holds only the
        // page returned by upstream, so `user_messages` is limited to
        // whatever list upstream provided.
        const userMessages = extractUserMessages(allMessages);

        const hasUpstreamPaging =
          typeof state?.has_more === "boolean" || "next_before" in state;
        const paged = hasUpstreamPaging
          ? {
              messages: allMessages,
              next_before: (state.next_before as string | null) ?? null,
              has_more: Boolean(state.has_more),
            }
          : paginateMessages(allMessages, limit, before);

        const responseBody: Record<string, unknown> = {
          messages: paged.messages,
          user_messages: userMessages,
          async_tasks: asyncTasks,
          next_before: paged.next_before,
          has_more: paged.has_more,
        };
        if (stale) responseBody.stale = true;
        if (summarized) {
          responseBody.summarized = true;
          responseBody.truncated = true;
        }
        const bodyText = JSON.stringify(responseBody);
        const updatedAt = await probeSessionUpdatedAt(threadId, authHeaders);
        if (updatedAt !== null) {
          storeStateCacheEntry(cacheKey, {
            body: bodyText,
            updatedAt,
            expiresAt: Date.now() + STATE_CACHE_TTL_MS,
          });
        }
        return new NextResponse(bodyText, {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      // GET /api/sessions/{id} -> GET /sessions/{id} (SQLite)
      const res = await proxyToAgent(`/sessions/${slug}`, {}, authHeaders);
      if (res.ok) {
        const session = await res.json();
        return NextResponse.json(session);
      }
      if (res.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }
      // Fall back to platform /threads for threads created before this fix
      const threadRes = await proxyToAgent(`/threads/${slug}`, {}, authHeaders);
      if (!threadRes.ok) {
        return NextResponse.json(
          { error: "Session not found" },
          { status: threadRes.status }
        );
      }
      const thread = await threadRes.json();
      return NextResponse.json(threadToSession(thread));
    } else {
      // GET /api/sessions -> list from SQLite, with platform fallback
      const limit = parseInt(searchParams.get("limit") || "10");
      const offset = parseInt(searchParams.get("offset") || "0");
      const archived = searchParams.get("archived");

      // Primary: SQLite-backed /sessions endpoint
      const sqliteParams = new URLSearchParams({
        limit: String(limit),
        offset: String(offset),
      });
      if (archived !== null) sqliteParams.set("archived", archived);
      const sqliteRes = await proxyToAgent(
        `/sessions?${sqliteParams.toString()}`,
        {},
        authHeaders
      );
      if (sqliteRes.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }

      let sessions: Array<Record<string, unknown>> = [];
      const seenThreadIds = new Set<string>();
      // Every thread the platform knows about, whether or not it survives the
      // filters below. A session row missing from this set has no thread left
      // — its transcript cannot be loaded, only its artifacts shown.
      const threadIds = new Set<string>();

      if (sqliteRes.ok) {
        const sqliteSessions = await sqliteRes.json();
        for (const s of sqliteSessions) {
          seenThreadIds.add(s.thread_id as string);
          sessions.push(s);
        }
      }

      // Only backfill untitled/legacy platform threads when unauthenticated
      // (local mode); authenticated users strictly see their own SQLite rows,
      // while still checking thread_exists against the platform set.
      const isAuthenticated = Boolean(
        authHeaders.authorization || authHeaders.cookie?.includes("sc_session=")
      );

      // Fallback: platform /threads/search for thread_exists (and local backfill)
      try {
        const platformRes = await proxyToAgent("/threads/search", {
          method: "POST",
          body: JSON.stringify({
            // Wide enough that an old thread falls inside the first page —
            // past it, a live thread would be misread as dangling.
            limit: Math.max(limit, 200),
            offset: 0,
            sort_by: "updated_at",
            sort_order: "desc",
            // Authenticated listings only need ids (thread_exists labels);
            // without select the dev server returns every thread's full
            // transcript values. Local mode also backfills from metadata and
            // timestamps below, so it still needs the full objects.
            ...(isAuthenticated ? { select: ["thread_id"] } : {}),
          }),
        }, authHeaders);
        if (platformRes.ok) {
          const threads = await platformRes.json();
          // Collected before any filtering: existence is a property of the
          // thread, not of whether it belongs in this listing.
          for (const t of Array.isArray(threads) ? threads : []) {
            if (t.thread_id) threadIds.add(t.thread_id as string);
          }
          if (!isAuthenticated && archived !== "1") {
            const platformThreads = (Array.isArray(threads) ? threads : []).filter(
              (t: Record<string, unknown>) => {
                const metadata = (t.metadata as Record<string, unknown>) || {};
                const graphId = metadata.graph_id;
                return !graphId || graphId === "main_agent";
              }
            );

            // Filter out suggestion threads
            const SUGGESTION_MARKER = "Suggest what the user could say next";
            const suggestionIds = new Set<string>();

            for (const t of platformThreads) {
              const tid = t.thread_id as string;
              if (seenThreadIds.has(tid)) continue; // already have this one
              const metadata = (t.metadata as Record<string, unknown>) || {};
              if (metadata.name) {
                // Titled threads from platform that aren't in SQLite yet:
                // backfill into sessions table
                sessions.push(threadToSession(t));
                seenThreadIds.add(tid);
                continue;
              }
              // Check for suggestion threads
              try {
                const stateRes = await proxyToAgent(`/threads/${tid}/state`, {}, authHeaders);
                if (stateRes.ok) {
                  const state = await stateRes.json();
                  const messages = (state?.values?.messages ?? []) as Array<
                    Record<string, unknown>
                  >;
                  const firstHuman = messages.find(
                    (m) =>
                      m.type === "human" && typeof m.content === "string"
                  );
                  if (
                    firstHuman &&
                    (firstHuman.content as string).startsWith(SUGGESTION_MARKER)
                  ) {
                    suggestionIds.add(tid);
                    continue;
                  }
                }
              } catch {
                // Can't check — include it
              }
              sessions.push(threadToSession(t));
              seenThreadIds.add(tid);
            }

            // Clean up suggestion threads
            for (const tid of suggestionIds) {
              proxyToAgent(`/threads/${tid}`, { method: "DELETE" }, authHeaders).catch(() => {});
            }
          }
        }
      } catch {
        // Platform fallback failed — that's OK, SQLite sessions are primary
      }

      // Label rows only when the platform actually answered. With `threadIds`
      // empty because the call failed, every row would be marked dangling and
      // the sidebar would hide sessions it merely could not verify; leaving
      // them unlabelled keeps the old timestamp rule in charge instead.
      if (threadIds.size > 0) {
        // Rows from the platform fallback are in the set by construction, so
        // this one pass labels both sources.
        for (const s of sessions) {
          s.thread_exists = threadIds.has(s.thread_id as string);
        }
      }

      // Sort by updated_at desc and apply limit/offset
      sessions.sort((a, b) => {
        const au = (a.updated_at as string) || "";
        const bu = (b.updated_at as string) || "";
        return bu.localeCompare(au);
      });
      const paged = sessions.slice(offset, offset + limit);

      return NextResponse.json(paged);
    }
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function POST(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const body = await req.json().catch(() => ({}));

    if (slug) {
      return NextResponse.json({ error: "Not found" }, { status: 404 });
    } else {
      // Create thread in the platform (needed for agent runs)
      const platformRes = await proxyToAgent("/threads", {
        method: "POST",
        body: JSON.stringify({
          metadata: body.metadata || {},
        }),
      }, authHeaders);
      if (!platformRes.ok) {
        return NextResponse.json(
          { error: "Failed to create session" },
          { status: platformRes.status }
        );
      }
      const thread = await platformRes.json();

      // Stamp ownership in SQLite before returning
      const sessionBody: Record<string, unknown> = { thread_id: thread.thread_id };
      if (body.metadata?.name) {
        sessionBody.name = body.metadata.name;
      }
      const sessionRes = await proxyToAgent("/sessions", {
        method: "POST",
        body: JSON.stringify(sessionBody),
      }, authHeaders);
      if (sessionRes.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }

      return NextResponse.json(threadToSession(thread));
    }
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function PATCH(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    const body = await req.json();
    const name = body.name !== undefined ? body.name
      : (body.metadata as Record<string, unknown>)?.name;

    const update: Record<string, unknown> = {};
    if (name !== undefined) update.name = name;
    if (body.archived !== undefined) update.archived = Boolean(body.archived);

    // Update our SQLite sessions table
    const res = await proxyToAgent(`/sessions/${slug}`, {
      method: "PATCH",
      body: JSON.stringify(update),
    }, authHeaders);

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to update session" },
        { status: res.status }
      );
    }

    const session = await res.json();
    return NextResponse.json(session);
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function DELETE(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    // Verify ownership before cancelling any runs or deleting the thread.
    const checkRes = await proxyToAgent(`/sessions/${slug}`, {}, authHeaders);
    if (checkRes.status === 401 || checkRes.status === 404) {
      return NextResponse.json(
        { error: checkRes.status === 401 ? "Authentication required" : "Session not found" },
        { status: checkRes.status }
      );
    }

    // ── Cancel all running runs before deleting the thread ──────────────
    // Without this, async subagents (which run on their own thread_ids)
    // continue executing even after the parent session is gone.

    // 1. Cancel subagent runs tracked in the parent thread's state.
    try {
      const stateRes = await proxyToAgent(`/threads/${slug}/state`, {}, authHeaders);
      if (stateRes.ok) {
        const state = await stateRes.json();
        const asyncTasks: Record<string, Record<string, unknown>> =
          state?.values?.async_tasks ?? {};
        const cancels: Promise<unknown>[] = [];
        for (const task of Object.values(asyncTasks)) {
          if (task.status === "running" || task.status === "pending") {
            cancels.push(
              proxyToAgent(
                `/threads/${task.thread_id}/runs/${task.run_id}/cancel`,
                { method: "POST" },
                authHeaders
              ).catch(() => {}) // best-effort — don't block delete on failure
            );
          }
        }
        // Fire all cancels concurrently
        if (cancels.length > 0) await Promise.allSettled(cancels);
      }
    } catch {
      // State fetch failed — proceed with delete anyway
    }

    // 2. Cancel any runs still active on the parent thread itself.
    try {
      const runsRes = await proxyToAgent(`/threads/${slug}/runs`, {}, authHeaders);
      if (runsRes.ok) {
        const runs: Array<{ run_id: string; status: string }> =
          await runsRes.json();
        const cancels: Promise<unknown>[] = [];
        for (const run of runs) {
          if (run.status === "running" || run.status === "pending") {
            cancels.push(
              proxyToAgent(
                `/threads/${slug}/runs/${run.run_id}/cancel`,
                { method: "POST" },
                authHeaders
              ).catch(() => {})
            );
          }
        }
        if (cancels.length > 0) await Promise.allSettled(cancels);
      }
    } catch {
      // Runs fetch failed — proceed with delete anyway
    }

    // ── Delete from both our SQLite table and the platform ──────────────
    const [sqliteRes] = await Promise.allSettled([
      proxyToAgent(`/sessions/${slug}`, { method: "DELETE" }, authHeaders),
      proxyToAgent(`/threads/${slug}`, { method: "DELETE" }, authHeaders),
    ]);

    if (sqliteRes.status === "fulfilled" && sqliteRes.value.ok) {
      return NextResponse.json({ ok: true });
    }

    // Even if SQLite delete failed, the platform delete might have succeeded
    return NextResponse.json({ ok: true });
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}
