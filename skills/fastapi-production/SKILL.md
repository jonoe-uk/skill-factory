---
name: fastapi-production
description: >
  Build, extend and review FastAPI services to a production standard: app factory and
  lifespan, typed settings with no secrets in code, Annotated dependencies, JWT auth with
  PyJWT and role checks, strict Pydantic v2 schemas, pure-ASGI security middleware,
  rate limiting, streaming (SSE), async SQLAlchemy 2.0, structured logging, tests with
  fakes and dependency overrides, and container deployment. Use this skill whenever the
  user is writing or changing Python API code that uses FastAPI or Starlette, adding an
  endpoint, auth, a database layer or tests to a FastAPI app, asking how to structure a
  FastAPI project, or wants a FastAPI codebase reviewed for security or production
  readiness, even if they only say "my Python API" or "uvicorn app" and never name
  FastAPI.
license: MIT
metadata:
  category: development
  summary: >-
    Build, extend and review FastAPI services to a production standard: auth, validation,
    security middleware, streaming, async SQLAlchemy, testing and deployment.
  version: 1.1.0
---

# FastAPI, production standard

This skill is a set of defaults that hold up in production, with the reasons behind
them. Most FastAPI tutorials stop at "it runs". The gap between that and a service you
can put on the internet is mostly the same dozen decisions every time; this skill makes
them for you so you can spend your attention on the domain.

Use the defaults unless the project already does something different on purpose. In an
existing codebase, match its conventions first and raise disagreements as suggestions,
rather than rewriting working code to fit this skill.

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Start a new service | Follow **New service** below, then read `references/app-and-config.md` |
| Add an endpoint or feature | Follow **Adding an endpoint** below |
| Add or fix login, tokens, roles | Read `references/auth.md` |
| Add a database | Read `references/database.md` |
| Stream responses, run background work | Read `references/streaming-and-background.md` |
| Harden headers, CORS, logging, rate limits | Read `references/security-and-observability.md` |
| Write or fix tests | Read `references/testing.md` |
| Ship it (Docker, uvicorn, health checks) | Read `references/deployment.md` |
| Review an existing codebase | Follow **Reviewing** below |

Read only the reference files the task needs. Each one is self-contained.

## The core rules, and why

1. **Build the app in a factory, `create_app(settings, container=None)`.** Tests can then
   build an app with their own settings and fakes, without import-time side effects or
   monkeypatching globals. Expose `app = create_app()` from a separate `asgi.py` for the
   server.

2. **Every setting comes from the environment through one `pydantic-settings` class.**
   Secrets are `SecretStr` with an empty default, and a `model_validator` refuses unsafe
   combinations at startup (a dev auth mode in production, a short signing key). Failing
   at boot beats a silent fallback such as `os.getenv("SECRET_KEY", "dev-secret")`, which
   ships a known key the first time someone forgets to set the variable.

3. **Wire long-lived objects once, in `lifespan`, and hand them to routes through a
   dependency.** Put clients, pools and services in a small container on `app.state`, read
   by `get_container(request)`. Do not create database engines or HTTP clients per
   request, and do not use the deprecated `@app.on_event`.

4. **Declare dependencies as `Annotated` aliases** (`CurrentUser = Annotated[User,
   Depends(get_current_user)]`). Route signatures stay short, and the same alias reused
   everywhere means a security dependency can't be forgotten on one route.

5. **Authorization lives in dependencies and services, never inline in a handler body.**
   `require_role("admin")` is a dependency that raises 403. Ownership checks ("is this
   conversation yours?") go in the data-access call, keyed by the caller's ID, and a miss
   returns **404, not 403**, so the API does not confirm that another user's object exists.

6. **Separate input and output models.** Inputs use `ConfigDict(extra="forbid")` and
   bounded fields (`max_length`, `ge`/`le`, `pattern`). Outputs are explicit
   `response_model`s, so an ORM object or internal field never leaks by accident.

7. **Errors never echo raw input or stack traces.** Override the `RequestValidationError`
   handler to return only `loc` and `msg`, and add a catch-all handler that logs the
   exception and returns `{"detail": "internal error", "request_id": ...}` with a 500.

8. **Don't block the event loop.** In `async def` code, use async libraries (`httpx`,
   async DB drivers, `asyncio.sleep`). If a library is sync-only, either make the endpoint
   a plain `def` (FastAPI runs it in a threadpool) or wrap the call in
   `await anyio.to_thread.run_sync(...)`. A single `requests.get` inside an `async def`
   stalls every other request on that worker.

9. **Write middleware as pure ASGI**, not `BaseHTTPMiddleware`. Pure ASGI works with
   streaming responses and keeps `contextvars` (request ID, user) intact. Use it for the
   request ID, security headers and the access log.

10. **Lock down what is public.** Explicit CORS origins, methods and headers (never `"*"`
    with credentials). Disable `/docs` and `/openapi.json` in production unless the API
    is meant to be public. Rate-limit expensive endpoints per user and return `429` with
    `Retry-After`.

11. **Log structured JSON with a request ID on every line.** Accept a caller's
    `X-Request-ID` only if it matches a strict pattern (otherwise generate one), so a
    client cannot inject text into your logs. Return the ID in the response and in error
    bodies so a user's bug report can be traced.

12. **Test through HTTP with fakes, not mocks of internals.** Build the app with
    `create_app(test_settings, container_with_fakes)`, mint real tokens with a test
    secret, and assert on status codes, headers and bodies. Include the negative cases:
    no token, expired token, wrong role, someone else's object, oversized input.

13. **Use the libraries' own skills for library APIs.** FastAPI and some other libraries
    ship agent skills inside their packages, matched to each release. Run
    `uvx library-skills --claude` once dependencies are installed: it links them into
    `.agents/` and `.claude/skills/`, and because they are links into the installed
    package, upgrading the library updates the skill. Re-run it after adding a library,
    and commit the links. Library skills win on how that library's API works, since they
    match the installed version; this skill wins on structure, security and testing rules.

## Project layout

```
app/
  asgi.py          # app = create_app()
  main.py          # create_app(): middleware, exception handlers, routers, lifespan
  config.py        # Settings (pydantic-settings) + get_settings()
  deps.py          # Container dataclass, build_container(), get_container()
  auth.py          # token verification, Principal, CurrentUser / require_role
  schemas.py       # request and response models
  middleware.py    # pure-ASGI request-context + security headers
  observability.py # JSON logging, request_id contextvar
  routes/          # one APIRouter per area: health.py, items.py, admin.py
  services/        # business logic, no FastAPI imports
  db/              # engine, session dependency, models, repositories
tests/
  conftest.py      # settings fixture, token factory, app/client fixtures
  fakes.py         # in-memory stand-ins for external services
```

Services take plain arguments and return plain objects; they don't import `Request` or
raise `HTTPException`. That keeps business logic testable without HTTP and reusable
from a worker or CLI. Routes translate between HTTP and the service.

## New service

1. Create the layout above. Start from `references/app-and-config.md`, which has a
   complete `main.py`, `config.py`, `deps.py` and `asgi.py` to adapt.
2. Add `/health` (liveness: process is up, no dependencies) and `/ready` (readiness:
   dependencies reachable, 503 if not). Orchestrators need both and they mean different
   things.
3. Add auth before the first real endpoint, from `references/auth.md`. Retrofitting auth
   means revisiting every route.
4. Set up `pyproject.toml` with `ruff` (include the `S`, `B`, `ASYNC` rule sets),
   `mypy --strict` with the pydantic plugin, and `pytest` with `asyncio_mode = "auto"`.
   A full example is in `references/deployment.md`.
5. Manage the environment with `uv` (`uv init`, `uv add`, commit `uv.lock`), then run
   `uvx library-skills --claude` and commit the links it creates (rule 13).
6. Write the first tests from `references/testing.md` before adding features.

## Adding an endpoint

Work through this list for each new route. Every item is there because it is a common
source of real bugs.

- [ ] Request body is a model with `extra="forbid"` and bounded fields; path and query
      params use `Annotated[int, Path(gt=0)]` / `Query(max_length=...)`.
- [ ] Explicit `response_model` (or a typed return annotation) that contains only fields
      the caller may see.
- [ ] The right auth dependency is in the signature (`CurrentUser`, `AdminUser`, ...).
- [ ] Any object looked up by ID is fetched **scoped to the caller**, and a miss is 404.
- [ ] Correct status codes: 201 for create, 204 with no body for delete, 409 for a
      conflict, 422 for semantic validation errors.
- [ ] No blocking calls in `async def`.
- [ ] Expensive or abusable? Rate-limit it.
- [ ] Security-relevant action? Write an audit record (who, what, outcome, request ID).
- [ ] Tests: the happy path, plus unauthenticated (401), wrong role (403), other user's
      object (404) and invalid input (422).

## Reviewing

1. Run the bundled checker for the mechanical issues:
   `python scripts/check_fastapi.py <path-to-app>` (add `--json` for machine-readable
   output). It flags default secrets, hard-coded keys, `jwt.decode` without
   `algorithms`, disabled signature checks, wildcard CORS with credentials, blocking
   calls in `async def`, `debug=True`, and deprecated APIs (`python-jose`, `passlib`,
   `datetime.utcnow`, `@app.on_event`). It exits 1 if it finds a high-severity issue, so
   it can run in CI. It's a quick first pass, so treat a clean run as "nothing obvious",
   not "secure".
2. Then read for what a script can't see, in this order: authorization on every route
   (look for routes with no auth dependency and for object lookups not scoped to the
   caller), input bounds, output models, error handling, event-loop blocking, secrets
   handling, CORS and docs exposure, tests for the negative paths.
3. Report findings most severe first, each with `file:line`, what goes wrong and a
   concrete fix. Separate real defects from style preferences.

## Library choices

| Need | Use | Avoid, and why |
|---|---|---|
| JWT | `PyJWT` (`pyjwt[crypto]` for RS256/JWKS) | `python-jose`: little maintenance and a history of CVEs |
| Password hashing | `pwdlib[argon2]` (`PasswordHash.recommended()`) | `passlib`: unmaintained, breaks on newer `bcrypt` |
| Settings | `pydantic-settings` | hand-rolled `os.getenv` scattered through modules |
| HTTP client | one shared `httpx.AsyncClient` created in lifespan | `requests` in async code (blocks); a new client per request |
| ORM | SQLAlchemy 2.0 async (`async_sessionmaker`) or SQLModel | 1.x-style `Query` API, `sessionmaker(class_=AsyncSession)` |
| Times | `datetime.now(UTC)`; DB columns `DateTime(timezone=True)` | `datetime.utcnow()` (deprecated, naive) |
| Server | `uvicorn` (`--workers N`, or one process per container) | `--reload` or `debug=True` outside development |

Check the installed versions in the project before writing code against them. These
defaults target FastAPI 0.115+, Pydantic 2.x and Python 3.11+.
