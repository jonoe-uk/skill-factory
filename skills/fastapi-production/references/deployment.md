# Deployment and tooling

## pyproject.toml

```toml
[project]
name = "example-api"
version = "1.0.0"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.32",
    "pydantic>=2.9",
    "pydantic-settings>=2.6",
    "pyjwt[crypto]>=2.9",
    "httpx>=0.27",
    "sqlalchemy[asyncio]>=2.0",
    "asyncpg>=0.30",
]

[project.optional-dependencies]
dev = ["pytest>=8.3", "pytest-asyncio>=0.24", "pytest-cov>=6", "asgi-lifespan>=2.1", "ruff>=0.7", "mypy>=1.13"]

[tool.ruff]
line-length = 120
target-version = "py312"

[tool.ruff.lint]
# S = bandit security rules, B = bugbear, ASYNC = blocking calls in async code
select = ["E", "F", "W", "I", "B", "UP", "S", "ASYNC", "RUF"]
ignore = ["S101"]                        # assert is fine in tests

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S105", "S106"]             # hard-coded test secrets are fine in tests

[tool.mypy]
python_version = "3.12"
strict = true
plugins = ["pydantic.mypy"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]
markers = ["integration: needs real infrastructure"]

[tool.coverage.run]
source = ["app"]
branch = true
```

Pin exact versions with a lock file (`uv lock`, `pip-compile`, or Poetry) for
deployments, and let Dependabot or Renovate propose updates.

## Dockerfile

```dockerfile
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /srv/api
COPY pyproject.toml ./
COPY app ./app
RUN pip install .

# Run as a non-root user with a fixed UID.
RUN useradd --uid 10001 --create-home appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "app.asgi:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "10.0.0.0/8", "--no-server-header"]
```

- Copy `pyproject.toml` before the code so the dependency layer caches.
- Add a `.dockerignore` (`.git`, `.env`, `.venv`, `tests`, `__pycache__`) so secrets and
  junk don't end up in the image.
- `--proxy-headers` with `--forwarded-allow-ips` set to your proxy's network gives
  correct client IPs and scheme. Allowing `*` lets any client spoof its IP.
- `--no-server-header` stops advertising the server and version.
- Compiled dependencies (ODBC drivers, `psycopg` without wheels) need a build stage;
  purge build tools in the same `RUN` layer.

## Processes and workers

- On Kubernetes, ECS or Cloud Run, run **one uvicorn process per container** and scale
  with replicas. The orchestrator handles restarts and load balancing.
- On a single VM, use `uvicorn --workers N` (about 1 to 2 per core for async workloads).
- Anything in process memory (rate-limit buckets, caches, in-memory sessions) is
  **per worker**. With more than one, move shared state to Redis or the database, or
  accept that each worker has its own copy.
- Don't use `--reload` outside development.

## Health checks

| Endpoint | Meaning | Checks | Failure |
|---|---|---|---|
| `/health` | liveness: the process is up | nothing external | orchestrator restarts the container |
| `/ready` | readiness: can serve traffic | DB ping, critical dependencies | removed from the load balancer, not restarted |

Don't put database checks in liveness. A database blip would then restart every replica
at once. Keep both unauthenticated, cheap, and free of any internal detail.

## Configuration and secrets

- All config through environment variables, read by `Settings`. Commit a `.env.example`
  with every variable and no real values. `.env` is in `.gitignore`.
- In production, inject secrets from the platform's secret store (Kubernetes Secrets,
  AWS Secrets Manager, Azure Key Vault, GCP Secret Manager). Prefer workload or managed
  identity over long-lived client secrets for cloud resources.
- The settings validator stops a misconfigured deploy at boot, which shows up as a failed
  rollout instead of a running but insecure service.

## CI pipeline

1. `ruff check .` and `ruff format --check .`
2. `mypy app`
3. `pytest --cov` (unit + HTTP tests with fakes)
4. `python scripts/check_fastapi.py app` (from this skill), which fails on high-severity findings
5. Build the image; scan it (`trivy image`, `grype`) and the dependencies (`pip-audit`)
6. Integration tests against real infrastructure, on main or nightly

## Behind a reverse proxy

- Terminate TLS at the proxy and send HSTS from the app (or the proxy, not both).
- Set body-size limits and timeouts at the proxy.
- For SSE/streaming, turn off proxy buffering (`X-Accel-Buffering: no` for nginx, or
  `proxy_buffering off`) and raise read timeouts.
- If the API is served under a path prefix, pass `root_path` (`uvicorn --root-path /api`)
  so generated URLs and docs are correct.
