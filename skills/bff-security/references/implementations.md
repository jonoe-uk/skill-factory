# BFF implementations

## Contents

- Next.js (App Router)
- Express
- FastAPI
- Streaming
- Token refresh
- Unit tests for the building blocks

## Next.js (App Router)

Three small modules and one catch-all route.

`lib/proxy-rules.ts`: the allowlist.

```ts
/** Paths the BFF may forward, and with which methods. Anything else is a 404. */
const RULES: { pattern: RegExp; methods: string[] }[] = [
  { pattern: /^me$/, methods: ["GET"] },
  { pattern: /^chat$/, methods: ["POST"] },
  { pattern: /^conversations$/, methods: ["GET"] },
  { pattern: /^conversations\/[0-9a-f-]{36}$/, methods: ["GET", "DELETE"] },
];

export function isAllowed(path: string, method: string): boolean {
  if (path.split("/").some((seg) => seg === "" || seg === "." || seg === "..")) return false;
  return RULES.some((r) => r.pattern.test(path) && r.methods.includes(method));
}

const ALLOWED_QUERY: Record<string, RegExp> = { limit: /^\d{1,4}$/, offset: /^\d{1,6}$/ };

export function safeQuery(search: URLSearchParams): string {
  const out = new URLSearchParams();
  for (const [k, v] of search) if (ALLOWED_QUERY[k]?.test(v)) out.set(k, v);
  const s = out.toString();
  return s ? `?${s}` : "";
}
```

`lib/origin.ts`: the CSRF check, against the configured public origin.

```ts
type Req = { headers: Headers; nextUrl: { origin: string } };

/** APP_BASE_URL is the source of truth; the request's own origin is only a dev fallback. */
export function appOrigin(req: Req, baseUrl = process.env.APP_BASE_URL): string {
  return baseUrl ? new URL(baseUrl).origin : req.nextUrl.origin;
}

export function isSameOrigin(req: Req, { required }: { required: boolean }): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return !required;
  return origin === appOrigin(req);
}
```

`lib/session.ts` (`import "server-only"`): returns the user's access token from the
encrypted session, refreshing it when near expiry, or `null`. Use your auth library's
session helper (Auth.js, Auth0 Next.js SDK, iron-session); never return the token to a
client component.

`app/api/[...path]/route.ts`: the proxy.

```ts
import { NextRequest, NextResponse } from "next/server";
import { isSameOrigin } from "@/lib/origin";
import { isAllowed, safeQuery } from "@/lib/proxy-rules";
import { getApiToken } from "@/lib/session";

export const dynamic = "force-dynamic";
const MAX_BODY_BYTES = 16 * 1024;
const API = process.env.API_URL!; // server-only

async function forward(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!isAllowed(path, req.method)) return NextResponse.json({ detail: "not found" }, { status: 404 });
  if (req.method !== "GET" && !isSameOrigin(req, { required: true }))
    return NextResponse.json({ detail: "bad origin" }, { status: 403 });

  const token = await getApiToken();
  if (!token) return NextResponse.json({ detail: "signed out" }, { status: 401 });

  let body: string | undefined;
  if (req.method === "POST" || req.method === "PUT" || req.method === "PATCH") {
    body = await req.text();
    if (new TextEncoder().encode(body).length > MAX_BODY_BYTES)
      return NextResponse.json({ detail: "body too large" }, { status: 413 });
  }

  const requestId = crypto.randomUUID().replaceAll("-", "");
  const upstream = await fetch(`${API}/v1/${path}${safeQuery(req.nextUrl.searchParams)}`, {
    method: req.method,
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      Accept: req.headers.get("accept") ?? "application/json",
      "X-Request-ID": requestId,
    },
    body,
    cache: "no-store",
    signal: AbortSignal.any([req.signal, AbortSignal.timeout(60_000)]),
  }).catch(() => null);

  if (!upstream) return NextResponse.json({ detail: "API unavailable", request_id: requestId }, { status: 502 });

  const headers = new Headers({
    "Content-Type": upstream.headers.get("content-type") ?? "application/json",
    "Cache-Control": "no-store",
    "X-Request-ID": upstream.headers.get("x-request-id") ?? requestId,
  });
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) headers.set("Retry-After", retryAfter);
  if (headers.get("Content-Type")?.startsWith("text/event-stream")) headers.set("X-Accel-Buffering", "no");
  return new Response(upstream.body, { status: upstream.status, headers });
}

export { forward as GET, forward as POST, forward as PUT, forward as PATCH, forward as DELETE };
```

Notes:

- Only `Content-Type`, `Cache-Control`, `Retry-After` and the request ID go back to the
  browser. Upstream `Set-Cookie` and internal headers are dropped by construction.
- `APP_BASE_URL` must be set in every deployment; inside Docker `req.nextUrl.origin` is the
  bind address.
- A dev-only login route must refuse to run when `NODE_ENV`/`APP_ENV` is production, not
  just be hidden from the UI.

## Express

```js
import express from "express";
import session from "express-session";

const app = express();
app.set("trust proxy", 1);
app.use(session({
  name: "__Host-sid",
  secret: process.env.SESSION_SECRET,            // 32+ random bytes
  resave: false,
  saveUninitialized: false,
  cookie: { httpOnly: true, secure: true, sameSite: "lax", path: "/", maxAge: 8 * 3600e3 },
  store: redisStore,                             // not the default MemoryStore
}));
app.use(express.json({ limit: "16kb" }));

const APP_ORIGIN = new URL(process.env.APP_BASE_URL).origin;
const RULES = [
  [/^me$/, ["GET"]],
  [/^chat$/, ["POST"]],
  [/^conversations\/[0-9a-f-]{36}$/, ["GET", "DELETE"]],
];

app.all("/api/*", async (req, res) => {
  const path = req.params[0];
  const ok = !path.split("/").some((s) => !s || s === "." || s === "..") &&
    RULES.some(([re, m]) => re.test(path) && m.includes(req.method));
  if (!ok) return res.status(404).json({ detail: "not found" });
  if (req.method !== "GET" && req.get("origin") !== APP_ORIGIN) return res.status(403).json({ detail: "bad origin" });
  const token = await accessTokenFor(req.session);   // refreshes if needed
  if (!token) return res.status(401).json({ detail: "signed out" });

  const upstream = await fetch(`${process.env.API_URL}/v1/${path}`, {
    method: req.method,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: ["GET", "DELETE"].includes(req.method) ? undefined : JSON.stringify(req.body),
    signal: AbortSignal.timeout(60_000),
  });
  res.status(upstream.status).type(upstream.headers.get("content-type") ?? "application/json");
  res.set("Cache-Control", "no-store");
  for await (const chunk of upstream.body) res.write(chunk);
  res.end();
});
```

## FastAPI

```python
import re
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI(docs_url=None, redoc_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    session_cookie="__Host-session",
    https_only=True,
    same_site="lax",
    max_age=8 * 3600,
)
APP_ORIGIN = "{0.scheme}://{0.netloc}".format(urlsplit(settings.app_base_url))
RULES = [(re.compile(r"^me$"), {"GET"}), (re.compile(r"^chat$"), {"POST"})]
client = httpx.AsyncClient(base_url=settings.api_url, timeout=60)


@app.api_route("/api/{path:path}", methods=["GET", "POST", "DELETE"])
async def proxy(path: str, request: Request):
    if any(s in {"", ".", ".."} for s in path.split("/")) or not any(
        rx.fullmatch(path) and request.method in m for rx, m in RULES
    ):
        raise HTTPException(404, "not found")
    if request.method != "GET" and request.headers.get("origin") != APP_ORIGIN:
        raise HTTPException(403, "bad origin")
    token = await access_token_for(request.session)
    if not token:
        raise HTTPException(401, "signed out")
    body = await request.body()
    if len(body) > 16 * 1024:
        raise HTTPException(413, "body too large")
    req = client.build_request(
        request.method,
        f"/v1/{path}",
        content=body or None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    upstream = await client.send(req, stream=True)
    return StreamingResponse(
        upstream.aiter_raw(),
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(upstream.aclose),
    )
```

## Streaming

- Pass the upstream body through as a stream (`new Response(upstream.body)`,
  `StreamingResponse`); do not buffer it to parse and re-serialise.
- Set `Content-Type: text/event-stream`, `Cache-Control: no-store`, and
  `X-Accel-Buffering: no` so nginx and similar proxies do not hold chunks back.
- Forward the client's abort signal so a closed tab stops the upstream request (and the LLM
  bill).
- On the client, use `fetch` with a streaming reader, not `EventSource`, when the request is
  a POST with a body. Parse events incrementally: split on blank lines, collect `data:`
  lines, handle `\r\n`.

## Token refresh

- Refresh on the server when the access token has less than a minute or two left, using
  the refresh token in the session. Keep access tokens short (5 to 15 minutes).
- Rotate refresh tokens if the identity provider supports it; store the new one.
- If refresh fails, clear the session and return 401 so the UI sends the user to sign in.
- Serialise concurrent refreshes per session, or two parallel requests will race and one
  refresh token will be rejected.

## Unit tests for the building blocks

```ts
import { describe, expect, it } from "vitest";
import { isAllowed, safeQuery } from "./proxy-rules";
import { isSameOrigin } from "./origin";

describe("isAllowed", () => {
  it("allows listed paths with listed methods", () => {
    expect(isAllowed("me", "GET")).toBe(true);
    expect(isAllowed("conversations/123e4567-e89b-12d3-a456-426614174000", "DELETE")).toBe(true);
  });
  it("refuses everything else", () => {
    expect(isAllowed("me", "POST")).toBe(false);
    expect(isAllowed("admin/users", "GET")).toBe(false);
    expect(isAllowed("conversations/../admin", "GET")).toBe(false);
    expect(isAllowed("me/", "GET")).toBe(false);
  });
});

it("drops unknown and malformed query parameters", () => {
  expect(safeQuery(new URLSearchParams("limit=10&url=http://x&offset=-1"))).toBe("?limit=10");
});

const req = (origin?: string) => ({ headers: new Headers(origin ? { origin } : {}), nextUrl: { origin: "http://0.0.0.0:3000" } });
it("compares Origin with the configured app origin, not the bind address", () => {
  process.env.APP_BASE_URL = "https://app.example.com";
  expect(isSameOrigin(req("https://app.example.com"), { required: true })).toBe(true);
  expect(isSameOrigin(req("http://0.0.0.0:3000"), { required: true })).toBe(false);
  expect(isSameOrigin(req(), { required: true })).toBe(false);
});
```
