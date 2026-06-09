import { NextRequest, NextResponse } from "next/server";

const AGENT_SERVER =
  process.env.AGENT_URL ||
  process.env.LANGGRAPH_DEPLOYMENT_URL ||
  "http://localhost:8123";

/**
 * Proxy session (thread) CRUD to the LangGraph Platform API's /threads endpoints.
 *
 * Mapping:
 *   GET    /api/sessions              -> POST /threads/search
 *   POST   /api/sessions              -> POST /threads
 *   GET    /api/sessions/[id]         -> GET  /threads/[id]
 *   PATCH  /api/sessions/[id]         -> PATCH /threads/[id]
 *   DELETE /api/sessions/[id]         -> DELETE /threads/[id]
 */

async function proxyToAgent(path: string, options: RequestInit = {}) {
  const url = `${AGENT_SERVER}${path}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });
  return res;
}

/** Extract a clean session object from a LangGraph thread */
function threadToSession(thread: Record<string, unknown>) {
  const metadata = (thread.metadata as Record<string, unknown>) || {};
  return {
    thread_id: thread.thread_id as string,
    name: (metadata.name as string) || null,
    created_at: thread.created_at as string,
    updated_at: thread.updated_at as string,
  };
}

export async function GET(req: NextRequest) {
  try {
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const searchParams = req.nextUrl.searchParams;

    if (slug) {
      // GET /api/sessions/{id} -> GET /threads/{id}
      const res = await proxyToAgent(`/threads/${slug}`);
      if (!res.ok) {
        return NextResponse.json(
          { error: "Session not found" },
          { status: res.status }
        );
      }
      const thread = await res.json();
      return NextResponse.json(threadToSession(thread));
    } else {
      // GET /api/sessions -> POST /threads/search
      const limit = parseInt(searchParams.get("limit") || "10");
      const offset = parseInt(searchParams.get("offset") || "0");
      const search = searchParams.get("search") || "";

      const body: Record<string, unknown> = {
        limit,
        offset,
        sort_by: "updated_at",
        sort_order: "desc",
      };

      // Filter by metadata.name if search provided
      if (search) {
        body.metadata = { name: search };
      }

      const res = await proxyToAgent("/threads/search", {
        method: "POST",
        body: JSON.stringify(body),
      });

      if (!res.ok) {
        return NextResponse.json(
          { error: "Failed to fetch sessions" },
          { status: res.status }
        );
      }

      const threads = await res.json();
      // Response is an array of threads
      const sessions = (Array.isArray(threads) ? threads : []).map(threadToSession);

      return NextResponse.json(sessions);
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const body = await req.json().catch(() => ({}));

    if (slug) {
      // POST /api/sessions/{id}/auto-title or other actions
      // Not routed to agent — handled separately if needed
      return NextResponse.json({ error: "Not found" }, { status: 404 });
    } else {
      // POST /api/sessions -> POST /threads
      const res = await proxyToAgent("/threads", {
        method: "POST",
        body: JSON.stringify({
          metadata: body.metadata || {},
        }),
      });

      if (!res.ok) {
        return NextResponse.json(
          { error: "Failed to create session" },
          { status: res.status }
        );
      }

      const thread = await res.json();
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    const body = await req.json();
    // PATCH /api/sessions/{id} -> PATCH /threads/{id}
    const patchBody: Record<string, unknown> = {};

    // Support both { name } shorthand and { metadata: { name } } full form
    if (body.name !== undefined) {
      patchBody.metadata = { ...((body.metadata as Record<string, unknown>) || {}), name: body.name };
    } else if (body.metadata) {
      patchBody.metadata = body.metadata;
    }

    const res = await proxyToAgent(`/threads/${slug}`, {
      method: "PATCH",
      body: JSON.stringify(patchBody),
    });

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to update session" },
        { status: res.status }
      );
    }

    const thread = await res.json();
    return NextResponse.json(threadToSession(thread));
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    // DELETE /api/sessions/{id} -> DELETE /threads/{id}
    const res = await proxyToAgent(`/threads/${slug}`, {
      method: "DELETE",
    });

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to delete session" },
        { status: res.status }
      );
    }

    return NextResponse.json({ ok: true });
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}
