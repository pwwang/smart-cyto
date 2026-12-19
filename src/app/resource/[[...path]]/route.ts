import { NextRequest } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

/**
 * Proxy /resource/* to the agent server's plot endpoint — filesystem-backed
 * locally, or served from the MCP host when SC_MCP_SERVER is set.
 *
 * Previously this was a build-time Next.js rewrite — which baked the
 * destination URL into the routes manifest at `next build` time and broke
 * in Docker (no agent env vars at build). A request-time proxy picks up the
 * runtime environment instead.
 */
export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ path?: string[] }> }
) {
  const { path = [] } = await params;
  const target = `${getAgentUrl()}/resource/${path
    .map(encodeURIComponent)
    .join("/")}`;
  try {
    const headers: Record<string, string> = { ...forwardAuthHeaders(req) };
    const range = req.headers?.get("range");
    if (range) headers.range = range;
    const res = Object.keys(headers).length
      ? await fetch(target, { headers })
      : await fetch(target);
    const responseHeaders: Record<string, string> = {
      "Content-Type":
        res.headers.get("content-type") || "application/octet-stream",
    };
    if (res.status === 200 && req.method === "GET") {
      responseHeaders["Cache-Control"] = "private, max-age=60";
    }
    return new Response(res.body, {
      status: res.status,
      headers: responseHeaders,
    });
  } catch {
    return new Response("Failed to fetch resource", { status: 502 });
  }
}
