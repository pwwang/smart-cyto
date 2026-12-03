import { NextRequest, NextResponse } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";

export const SESSION_COOKIE = "sc_session";

export interface AuthUser {
  id: string;
  username: string;
  role: string;
  created_at?: string;
  disabled?: boolean;
}

export function authMode(): "off" | "optional" | "required" {
  const raw = (process.env.SC_AUTH_MODE || "optional").trim().toLowerCase();
  if (raw === "off" || raw === "required") return raw;
  return "optional";
}

/** Extract incoming ``cookie`` and ``authorization`` headers to forward to the agent. */
export function forwardAuthHeaders(
  req?: { headers?: Headers | { get(name: string): string | null } } | null
): Record<string, string> {
  const out: Record<string, string> = {};
  const headers = req?.headers;
  if (!headers || typeof headers.get !== "function") return out;
  const auth = headers.get("authorization");
  if (auth) out.authorization = auth;
  const cookie = headers.get("cookie");
  if (cookie) out.cookie = cookie;
  return out;
}

/** Parse a named cookie value out of a raw ``Cookie`` header. */
function parseCookie(cookieHeader: string | null, name: string): string | null {
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    if (key === name) {
      const val = part.slice(idx + 1).trim();
      return val ? decodeURIComponent(val) : null;
    }
  }
  return null;
}

/** Resolve a ``Bearer <token>`` header string from ``Authorization`` or ``sc_session`` cookie. */
export function cookieBearerToken(req?: Request | null): string | null {
  const headers = req?.headers;
  if (!headers || typeof headers.get !== "function") return null;
  const auth = headers.get("authorization");
  if (auth && auth.toLowerCase().startsWith("bearer ")) {
    return auth;
  }
  const tok = parseCookie(headers.get("cookie"), SESSION_COOKIE);
  return tok ? `Bearer ${tok}` : null;
}

/**
 * Resolve the current authenticated user from the agent's ``/auth/me``.
 * Never trusts any client-supplied user id — only the session cookie or Bearer token.
 */
export async function currentUser(req?: Request): Promise<AuthUser | null> {
  const headers: Record<string, string> = {};
  if (req) {
    Object.assign(headers, forwardAuthHeaders(req));
  } else {
    try {
      const { cookies } = await import("next/headers");
      const store = await cookies();
      const tok = store.get(SESSION_COOKIE)?.value;
      if (tok) headers.cookie = `${SESSION_COOKIE}=${tok}`;
    } catch {
      // Outside a Next.js request context
    }
  }

  try {
    const res = await fetch(`${getAgentUrl()}/auth/me`, {
      headers,
      cache: "no-store",
    });
    if (!res.ok) return null;
    return (await res.json()) as AuthUser;
  } catch {
    return null;
  }
}

type RouteHandler<TArgs extends unknown[]> = (
  req: NextRequest,
  ...args: TArgs
) => Promise<Response> | Response;

/**
 * Wrap a Next.js API route handler to enforce ``SC_AUTH_MODE=required``.
 * In ``off`` / ``optional`` modes, passes through without blocking.
 */
export function withAuth<TArgs extends unknown[]>(
  handler: RouteHandler<TArgs>
): RouteHandler<TArgs> {
  return async (req: NextRequest, ...args: TArgs) => {
    if (authMode() === "required") {
      const user = await currentUser(req);
      if (!user) {
        return NextResponse.json(
          { error: "Authentication required" },
          { status: 401 }
        );
      }
    }
    return handler(req, ...args);
  };
}
