# fastapi-production

A Claude skill for building, extending and reviewing FastAPI services to a production
standard: the dozen decisions most tutorials skip, made for you, with the reasons.

## What it covers

- **App structure**: app factory, `lifespan`, a small dependency container, versioned routers
- **Configuration**: `pydantic-settings`, `SecretStr`, startup validators that refuse unsafe config
- **Auth**: PyJWT verification (JWKS/RS256, fixed algorithms, `aud`/`iss`/required claims, max token age),
  role dependencies, owner-scoped queries that return 404, `pwdlib` password hashing
- **Validation**: strict input models (`extra="forbid"`, bounded fields), separate output models,
  error handlers that never echo input or stack traces
- **Security and observability**: pure-ASGI middleware for request IDs, security headers and access logs;
  JSON logging; CORS; per-user rate limiting; an OWASP API Top 10 map
- **Streaming and background work**: SSE done right, `BackgroundTasks` vs lifespan tasks vs a queue, timeouts
- **Database**: async SQLAlchemy 2.0, sessions, models, pagination, Alembic, sync drivers
- **Testing**: HTTP tests with fakes, a token factory, and the negative tests every API needs
- **Library skills**: `uvx library-skills --claude` to link the skills FastAPI and other libraries ship in their packages, matched to the installed version
- **Deployment**: `pyproject.toml` with ruff/mypy/pytest, a non-root Dockerfile, workers, health vs readiness, CI

It also ships `scripts/check_fastapi.py`, a dependency-free static checker (stdlib `ast`
only) that flags default and hard-coded secrets, `jwt.decode` without `algorithms`,
disabled JWT verification, wildcard CORS with credentials, blocking calls in `async def`,
`debug=True`, and deprecated APIs. It exits 1 on high-severity findings, so it can run in CI:

```bash
python scripts/check_fastapi.py app/
```

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install fastapi-production@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Targets

FastAPI 0.115+, Pydantic 2.x, SQLAlchemy 2.0, Python 3.11+.

The patterns come from [Guarded SQL](https://github.com/jonoe-uk/guarded-sql), an open-source
natural-language-to-SQL API whose FastAPI backend uses them in production.

## License

MIT, see the repository [LICENSE](../../LICENSE).
