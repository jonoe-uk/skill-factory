# bff-security

A Claude skill for building and reviewing a backend-for-frontend that keeps access tokens and API keys out of the browser.

## What it covers

- Server-side sign-in and sessions in `HttpOnly`, `Secure`, `SameSite`, `__Host-` cookies
- A same-origin proxy that forwards only an allowlist of paths, methods and query parameters
- CSRF defence with `Origin` checks against the configured public origin
- Attaching tokens server-side, token refresh, logout, body limits, timeouts, request IDs, safe errors
- Streaming (SSE) through the proxy, and calling LLM APIs without exposing keys
- Security headers, CSP with `connect-src 'self'`, CORS, caching
- Implementations for Next.js (App Router), Express and FastAPI, with unit and integration tests

## Bundled tool

**`scripts/probe_bff.py`**: probes a running BFF over HTTP and reports missing headers and loose CSP, cookie flags, cross-origin and Origin-less POSTs that succeed, unlisted paths and methods that are forwarded, path traversal through the proxy, CORS reflection with credentials, and token-shaped strings in responses. Stdlib only; exits 1 on any high-severity finding.

```bash
python scripts/probe_bff.py http://localhost:3000 --allowed GET:/api/me --allowed POST:/api/chat \
  --not-allowed GET:/api/admin/users --cookie "session=..."
```

Only probe apps you own or are authorised to test.

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install bff-security@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`fastapi-production`](../fastapi-production/): validating the tokens the BFF forwards, on the API side
- [`llm-prompt-injection-defense`](../llm-prompt-injection-defense/): when the BFF fronts an LLM feature

## License

MIT, see the repository [LICENSE](../../LICENSE).
