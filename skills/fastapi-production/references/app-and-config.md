# App factory, settings and the container

A complete starting point. Adapt names, delete what the service does not need.

## config.py

```python
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # auth
    jwt_issuer: str = ""
    jwt_audience: str = ""
    jwks_url: str = ""                       # RS256 from an identity provider
    jwt_secret: SecretStr = SecretStr("")    # HS256, dev/test only
    roles_claim: str = "roles"
    max_token_age_seconds: int = 900

    # infrastructure
    database_url: SecretStr = SecretStr("")  # contains a password, so SecretStr
    cors_origins: list[str] = ["http://localhost:3000"]

    # limits
    rate_limit_per_minute: int = 30
    rate_limit_burst: int = 5
    page_size_max: int = Field(default=100, ge=1, le=1000)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @model_validator(mode="after")
    def _safety_checks(self) -> Settings:
        if self.is_production and not self.jwks_url:
            raise ValueError("JWKS_URL is required in production (HS256 dev tokens are not allowed)")
        if not self.jwks_url and len(self.jwt_secret.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters when JWKS_URL is not set")
        if self.is_production and "*" in self.cors_origins:
            raise ValueError("CORS_ORIGINS may not contain '*' in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

Why each piece:

- `SecretStr` keeps secrets out of `repr()`, logs and tracebacks. Call
  `.get_secret_value()` only at the point of use.
- Empty defaults plus a validator mean a missing secret stops the app at boot with a
  clear message, instead of running with a guessable value.
- `extra="ignore"` lets the same `.env` hold variables for other tools.
- `list[str]` fields read JSON from the environment: `CORS_ORIGINS='["https://app.example.com"]'`.
- `@lru_cache` makes `get_settings()` a cheap singleton; tests bypass it by passing
  settings into `create_app` (below).

## deps.py

```python
from __future__ import annotations

from dataclasses import dataclass

import httpx
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, AsyncSession

from app.config import Settings
from app.ratelimit import RateLimiter


@dataclass
class Container:
    settings: Settings
    http: httpx.AsyncClient
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    limiter: RateLimiter


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container
```

A plain dataclass is enough. It gives one place to see every long-lived dependency, and
tests swap any field for a fake. Avoid a DI framework unless the project already has one.

## main.py

```python
from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings, get_settings
from app.deps import Container
from app.middleware import RequestContextMiddleware
from app.observability import configure_logging, request_id_var
from app.ratelimit import RateLimiter
from app.routes import health, items

log = logging.getLogger("app")


async def build_container(settings: Settings) -> Container:
    engine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    return Container(
        settings=settings,
        http=httpx.AsyncClient(timeout=httpx.Timeout(10.0)),
        engine=engine,
        sessions=async_sessionmaker(engine, expire_on_commit=False),
        limiter=RateLimiter(settings.rate_limit_per_minute, settings.rate_limit_burst),
    )


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = app.state.container is None          # tests may inject their own
        if owned:
            app.state.container = await build_container(settings)
        log.info("started", extra={"env": settings.app_env})
        try:
            yield
        finally:
            if owned:
                await app.state.container.http.aclose()
                await app.state.container.engine.dispose()

    app = FastAPI(
        title="Example API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.container = container
    # Routes that depend on get_settings() see the same object the app was built with.
    app.dependency_overrides[get_settings] = lambda: settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,              # bearer tokens, not cookies
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    # Added last = outermost, so it also wraps CORS responses and errors.
    app.add_middleware(RequestContextMiddleware, hsts=settings.is_production)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Return where and why, never the raw input (it may be huge or hostile).
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors, "request_id": request_id_var.get()}, status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse({"detail": "internal error", "request_id": request_id_var.get()}, status_code=500)

    app.include_router(health.router)
    app.include_router(items.router)
    return app
```

## asgi.py

```python
from app.main import create_app

app = create_app()
```

Keeping this separate means importing `app.main` (in tests, scripts, a worker) never
builds an app or reads the environment.

## Routers

```python
# app/routes/items.py
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app.auth import CurrentUser
from app.deps import Container, get_container
from app.schemas import ItemCreate, ItemOut
from app.services import items as svc

router = APIRouter(prefix="/v1/items", tags=["items"])
ContainerDep = Annotated[Container, Depends(get_container)]
ItemId = Annotated[int, Path(gt=0)]


@router.post("", response_model=ItemOut, status_code=status.HTTP_201_CREATED)
async def create_item(body: ItemCreate, user: CurrentUser, c: ContainerDep) -> ItemOut:
    async with c.sessions() as session, session.begin():
        item = await svc.create(session, owner_id=user.subject, data=body)
    return ItemOut.model_validate(item)


@router.get("/{item_id}", response_model=ItemOut)
async def get_item(item_id: ItemId, user: CurrentUser, c: ContainerDep) -> ItemOut:
    async with c.sessions() as session:
        item = await svc.get_for_owner(session, item_id, owner_id=user.subject)
    if item is None:
        # 404 whether it doesn't exist or belongs to someone else.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="item not found")
    return ItemOut.model_validate(item)
```

Version the URL prefix (`/v1`) from the start; it costs nothing and makes breaking
changes possible later. For a session-per-request dependency instead of `async with` in
each route, see `database.md`.

## Exceptions from services

Services shouldn't raise `HTTPException`. Give them domain exceptions and map those once:

```python
class NotFound(Exception): ...
class Conflict(Exception): ...

@app.exception_handler(NotFound)
async def _not_found(_: Request, exc: NotFound) -> JSONResponse:
    return JSONResponse({"detail": str(exc) or "not found", "request_id": request_id_var.get()}, status_code=404)
```
