import { NextRequest } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

async function proxyAuth(
  req: NextRequest,
  { params }: { params: Promise<{ slug: string[] }> }
) {
  const { slug = [] } = await params;
  const target = `${getAgentUrl()}/auth/${slug
    .map(encodeURIComponent)
    .join("/")}${req.nextUrl.search}`;

  const headers: Record<string, string> = {
    ...forwardAuthHeaders(req),
  };
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;

  const init: RequestInit = {
    method: req.method,
    headers,
    cache: "no-store",
  };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = await req.text();
  }

  try {
    const upstream = await fetch(target, init);
    const outHeaders = new Headers();
    const outCt = upstream.headers.get("content-type");
    if (outCt) outHeaders.set("content-type", outCt);

    const setCookies =
      typeof upstream.headers.getSetCookie === "function"
        ? upstream.headers.getSetCookie()
        : upstream.headers.get("set-cookie")
          ? [upstream.headers.get("set-cookie")!]
          : [];
    for (const cookie of setCookies) {
      outHeaders.append("set-cookie", cookie);
    }

    return new Response(upstream.body, {
      status: upstream.status,
      headers: outHeaders,
    });
  } catch {
    return new Response(JSON.stringify({ detail: "Auth server unavailable" }), {
      status: 502,
      headers: { "content-type": "application/json" },
    });
  }
}

export const GET = proxyAuth;
export const POST = proxyAuth;
