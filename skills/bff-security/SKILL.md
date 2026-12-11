---
name: bff-security
description: >
  Build and review a backend-for-frontend (BFF) that keeps access tokens and API keys out of
  the browser: server-side sessions in httpOnly, Secure, SameSite cookies, a same-origin
  proxy that forwards only an allowlist of paths, methods and query parameters, Origin
  checks against CSRF, body size limits, request IDs, SSE and streaming passthrough,
  security headers and CSP, token refresh and logout, plus a probe script that tests a
  running BFF from the outside. Use this skill whenever the user builds or reviews a web
  frontend (Next.js, Remix, SvelteKit, Nuxt, Express, FastAPI, ASP.NET) that calls its own
  API or an LLM API, asks where to store JWTs or API keys, mentions localStorage tokens,
  CORS problems, CSRF, cookie settings, an API proxy route, or "hide my OpenAI/Anthropic
  key", even if they never say BFF.
license: MIT
metadata:
  category: security
  summary: >-
    Keep tokens and API keys out of the browser with a backend-for-frontend: httpOnly
    sessions, an allowlist proxy, CSRF Origin checks, headers, and a probe script.
  version: 1.0.0
---

# Backend-for-frontend security

A BFF is a thin server that belongs to the web app. The browser talks only to it, on the
same origin, with a session cookie. The BFF holds the real credentials (OAuth access
tokens, API keys) and calls the APIs on the user's behalf. **Anything JavaScript can read,
an XSS bug can steal**, so tokens that never reach the browser cannot be stolen from it.

```
browser ──cookie──▶ BFF (same origin) ──Bearer token / API key──▶ API, LLM provider
   no tokens          holds session,          short-lived, server-side only
   in JS              allowlist, CSRF check
```

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Add a BFF to an app, or move tokens out of the browser | Follow **Building a BFF**, then the stack guide in `references/implementations.md` |
| Review an existing BFF or proxy route | Follow **Reviewing a BFF**, then run `scripts/probe_bff.py` |
| Call an LLM API from a web app | Read "LLM API keys" below |
| Stream responses (SSE, chat) through the BFF | Read "Streaming" in `references/implementations.md` |
| Set security headers and CSP | Read `references/headers-and-cookies.md` |

The API behind the BFF still validates every token itself (signature, issuer, audience,
expiry); the fastapi-production skill covers that side. If the BFF fronts an LLM feature,
also use the llm-prompt-injection-defense skill.

## Building a BFF

1. **Sign-in happens on the server.** Use the authorization code flow with PKCE, run by the
   BFF (a confidential client). Tokens arrive at the BFF's callback and are stored in an
   encrypted server-side session or an encrypted cookie. Never in `localStorage`,
   `sessionStorage`, a readable cookie, or a JavaScript variable.
2. **The session cookie is `HttpOnly; Secure; SameSite=Lax` (or `Strict`); `Path=/`,** with a
   `__Host-` name prefix where the framework allows it, and a lifetime no longer than the
   session's.
3. **One catch-all proxy route, with an allowlist.** `/api/<path>` forwards only listed
   path patterns, each with its allowed methods, and only listed query parameters with
   validated values. Everything else is a 404. The browser cannot make the BFF call an
   arbitrary upstream URL.
4. **CSRF: check `Origin` on every state-changing request.** For POST, PUT, PATCH and
   DELETE, require the `Origin` header to equal the app's public origin (from config, not
   from the request's Host). SameSite cookies are the second layer, not the only one.
5. **Attach credentials server-side.** The proxy reads the session, refreshes the access
   token if it is near expiry, and sets `Authorization: Bearer ...` on the upstream call.
   Strip incoming `Authorization`, `Cookie` and hop-by-hop headers before forwarding.
6. **Limit what passes through.** Cap request bodies (e.g. 8 to 64 KB for JSON APIs), set an
   upstream timeout, forward the client's abort signal, and pass back only the response
   headers the browser needs (`Content-Type`, `Retry-After`, a request ID).
7. **Stamp a request ID** on every upstream call and return it, so a user-visible error can
   be matched to API logs.
8. **Return errors without internals.** No upstream URLs, stack traces or token contents in
   responses.
9. **Set security headers on every response**: CSP with `connect-src 'self'` (the browser
   needs to reach only the BFF), `frame-ancestors 'none'`, `X-Content-Type-Options`,
   `Referrer-Policy`, HSTS in production. See `references/headers-and-cookies.md`.
10. **Log out properly.** Clear the session server-side, expire the cookie, and end the
    identity provider session (RP-initiated logout) if the app owns the sign-in.

## Reviewing a BFF

Check each item; anything marked fails a review.

| Check | Fails when |
|---|---|
| Token storage | Any access, refresh or ID token, or any API key, is readable by browser JS (localStorage, readable cookie, `NEXT_PUBLIC_*`/`VITE_*` env var, a JSON response) |
| Cookie flags | Session cookie lacks `HttpOnly` or `Secure`, or has `SameSite=None` without need |
| Proxy scope | The proxy forwards any path (`/api/*` → `upstream/*`) or takes an upstream URL from the request |
| Methods | GET-only endpoints accept POST or DELETE through the proxy |
| CSRF | State-changing routes do not check `Origin`, or compare it with the request's own `Host` |
| CORS | The BFF sends `Access-Control-Allow-Origin` reflecting the caller, with credentials |
| Headers | Incoming `Authorization`/`Cookie` forwarded upstream; upstream `Set-Cookie` passed to the browser |
| Limits | No body size limit or timeout on proxied requests |
| Errors | Upstream errors or stack traces returned verbatim |
| Dev shortcuts | A dev login or mock auth route is reachable in production |

Then probe the running app:

```bash
python scripts/probe_bff.py https://app.example.com \
  --allowed GET:/api/me --allowed POST:/api/chat \
  --not-allowed GET:/api/admin/users --not-allowed DELETE:/api/me \
  --cookie "session=..."
```

The probe checks security headers and CSP, cookie flags on `Set-Cookie`, that a
cross-origin POST is refused, that unlisted paths and methods are refused, that path
traversal (`/api/../`) is refused, that no token-shaped strings appear in responses,
and that CORS does not reflect arbitrary origins. It exits 1 on any high-severity
finding. See `references/testing.md` for options and unit tests.

## LLM API keys

A web app that calls an LLM provider must do so from the BFF:

- The key lives in a server-only environment variable. Never prefix it for client exposure
  (`NEXT_PUBLIC_`, `VITE_`, `PUBLIC_`, `REACT_APP_`), and check the built JS bundle for it.
- The browser posts the user's message to a BFF route; the BFF builds the prompt, calls the
  provider, and streams the answer back. The browser never chooses the model, system
  prompt, tools or `max_tokens` beyond an allowlist.
- Rate-limit per signed-in user and cap input length at the BFF, or anyone with a session
  can spend your budget.

## Common mistakes

- **"We use JWTs, so we don't need sessions."** A JWT in `localStorage` is a bearer secret
  exposed to every script on the page. The BFF can still forward a JWT to the API; it just
  keeps it.
- **Checking `Origin` against `Host`.** Behind a proxy or in a container, the request's own
  origin is the bind address (`http://0.0.0.0:3000`). Compare against the configured public
  URL.
- **Allowing a missing `Origin` on JSON POSTs.** Modern browsers send `Origin` on every
  cross-origin and same-origin POST from `fetch`. Require it for JSON APIs; only classic form
  posts may need a fallback.
- **Proxying with a regex like `/^conversations\/.+$/`.** `.+` matches `../admin`. Use exact
  shapes (`[0-9a-f-]{36}` for a UUID) and normalise the path first.
- **Forgetting SSE buffering.** Reverse proxies buffer streamed responses unless told not to
  (`X-Accel-Buffering: no`, `Cache-Control: no-store`).
