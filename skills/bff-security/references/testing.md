# Testing a BFF

## The probe

`scripts/probe_bff.py` tests a running BFF over HTTP, without a browser. Point it at a
local, staging or preview deployment you own.

```bash
python scripts/probe_bff.py http://localhost:3000 \
  --allowed GET:/api/v1/me --allowed POST:/api/v1/chat \
  --not-allowed GET:/api/v1/admin/users --not-allowed DELETE:/api/v1/me \
  --cookie "$(cat .probe-cookie)"
```

| Option | Meaning |
|---|---|
| `--allowed METHOD:/path` | A route the proxy should forward. The first one is also used for traversal tests |
| `--not-allowed METHOD:/path` | A route that must be refused (403, 404 or 405) |
| `--csrf-route METHOD:/path` | State-changing route for the Origin tests (default: first allowed non-GET) |
| `--cookie` | Cookie header of a signed-in **test** user; without it, auth-gated routes return 401 and some checks are inconclusive |
| `--page` | HTML page to check headers on (default `/`) |
| `--json` | Machine-readable findings |

What it checks:

| Check | High severity when |
|---|---|
| allowlist | A `--not-allowed` route returns a non-error status |
| traversal | `/../`, `..%2f` or `%2e%2e/` variants of an allowed path return 2xx |
| csrf | The CSRF route accepts a request with `Origin: https://evil.example` (no Origin accepted is medium) |
| cors | A route reflects an arbitrary Origin with `Access-Control-Allow-Credentials: true` |
| token-exposure | A JWT, API key or bearer token appears in a response body or header |
| cookies | A session-like cookie lacks `HttpOnly`, or lacks `Secure` over HTTPS |
| headers | Missing CSP, loose `connect-src`, no clickjacking protection, no HSTS on HTTPS (medium) |

Exit code 1 on any high finding, so it can run in CI against a preview deployment.

Limits: it cannot see what client JavaScript does with data (check the bundle and code for
`localStorage` and `NEXT_PUBLIC_`/`VITE_` secrets), it does not test token refresh or
logout, and it treats any 2xx on a traversal path as a finding even if the app serves a
harmless page there. Read each finding before acting on it.

## Checks the probe cannot do

- **Built bundle secrets**: after a production build, search the output for key prefixes.
  ```bash
  grep -rEo "sk-ant-[A-Za-z0-9_-]{10,}|sk-(proj-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}" .next/static dist build 2>/dev/null
  ```
- **Browser storage**: search the source for `localStorage.setItem`, `sessionStorage` and
  `document.cookie` writes involving tokens.
- **Logout**: sign out, then replay the old cookie against an allowed route; it must 401.
- **Dev routes in production**: request the dev login route on a production build; it must
  404 or refuse.

## Unit tests

Test the building blocks directly; they are pure functions. See "Unit tests for the
building blocks" in `implementations.md` for Vitest examples of the allowlist, query
filter and Origin check. Add a test for every path pattern you add to the allowlist,
including a traversal attempt against it.

## Integration tests

Run the proxy route against a fake upstream that records requests, and assert:

- The upstream receives `Authorization: Bearer <session token>` and no browser `Cookie`.
- Unknown query parameters are dropped before forwarding.
- A body over the limit gets 413 without reaching upstream.
- Upstream `Set-Cookie` and internal headers do not reach the browser.
- An SSE response arrives in chunks (read the stream and check the first event arrives
  before the upstream finishes).
