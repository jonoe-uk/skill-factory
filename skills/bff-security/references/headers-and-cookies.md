# Headers and cookies

## Session cookie

```
Set-Cookie: __Host-session=<opaque or encrypted>; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=28800
```

| Attribute | Why |
|---|---|
| `HttpOnly` | JavaScript cannot read it, so XSS cannot steal the session |
| `Secure` | Sent only over HTTPS |
| `SameSite=Lax` | Not sent on cross-site POSTs or subresource requests; `Strict` also drops it on cross-site navigation (safer, but users arriving from links appear signed out) |
| `__Host-` prefix | Browser enforces `Secure`, `Path=/` and no `Domain`, so a subdomain cannot overwrite it |
| `Max-Age` | No longer than the server-side session; do not create "remember me forever" cookies by default |

The cookie value is a random session ID (server-side store) or an encrypted, authenticated
blob (iron-session, Auth.js JWE). A signed-but-readable JWT in a cookie leaks its claims.

Other cookies the BFF sets (preferences, CSRF tokens if used) follow the same rules unless
the frontend must read them, in which case they must hold nothing sensitive.

## Security headers

Set them on every response from the BFF, including errors and API routes.

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
  img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none';
  base-uri 'self'; form-action 'self' https://login.example.com; object-src 'none'
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
Cross-Origin-Opener-Policy: same-origin
```

CSP notes:

- **`connect-src 'self'`** is the BFF's payoff: the browser only ever needs to talk to its own
  origin. If it needs anything else, ask why.
- **`script-src`**: frameworks that inject inline bootstrap scripts (Next.js) need nonces or
  `'unsafe-inline'`. Prefer nonces; if you must use `'unsafe-inline'`, keep the rest of the
  policy tight. Allow `'unsafe-eval'` in development only.
- **`img-src 'self' data:`** blocks image-based data exfiltration, which matters if the page
  renders model output or user content.
- **`form-action`** must include the identity provider if sign-in uses a form post to it.
- Roll out with `Content-Security-Policy-Report-Only` first if the app is large.

Remove headers that advertise the stack: `X-Powered-By` (`poweredByHeader: false` in
Next.js, `app.disable("x-powered-by")` in Express), `Server` where possible.

## CORS

A BFF serves its own frontend from the same origin, so it needs **no CORS headers at all**.
If a review finds `Access-Control-Allow-Origin` on BFF routes:

- Reflecting the request's `Origin` together with `Access-Control-Allow-Credentials: true`
  lets any website make authenticated requests as the user. Remove it.
- `*` without credentials is harmless for public data, but has no reason to exist on a BFF.

The API behind the BFF should not allow browser origins either; only the BFF calls it.

## Caching

Proxied API responses carry user data: send `Cache-Control: no-store` so shared caches and
the browser's back/forward cache do not keep them. Static assets can be cached normally.
