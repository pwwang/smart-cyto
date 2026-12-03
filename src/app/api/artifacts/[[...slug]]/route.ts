import { NextRequest } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

/**
 * Proxy /api/artifacts/<session_id> to the agent server's session listing.
 *
 * The `[[...slug]]` catch-all carries the preview route too — its `?path=`
 * query is forwarded verbatim, so both endpoints share this one proxy.
 *
 * Same request-time proxy pattern as /resource/*: the agent server owns the
 * filesystem view (it reads the files locally, or from the MCP host when
 * SC_MCP_SERVER is set), so the browser only ever talks to this origin.
 * Status codes pass through — an unknown session is the agent's 404 to
 * report, not something to flatten into an empty list.
 */
export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ slug?: string[] }> }
) {
  const { slug = [] } = await params;
  const target = `${getAgentUrl()}/artifacts/${slug
    .map(encodeURIComponent)
    .join("/")}${req.nextUrl.search}`;
  try {
    const authHeaders = forwardAuthHeaders(req);
    const res = Object.keys(authHeaders).length
      ? await fetch(target, { headers: authHeaders })
      : await fetch(target);
    return new Response(res.body, {
      status: res.status,
      headers: {
        "Content-Type": res.headers.get("content-type") || "application/json",
      },
    });
  } catch {
    return new Response("Failed to fetch artifacts", { status: 502 });
  }
}
