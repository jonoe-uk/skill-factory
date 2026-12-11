# Testing

## Approach

- Test **through HTTP**, with the real app, real middleware and real auth. Swap only
  the things that leave the process (database, LLM, payment provider, email) for
  fakes.
- **Fakes over mocks.** A fake is a small working implementation of the same interface
  (in-memory store, scripted LLM). Tests that use it read like behaviour. `MagicMock`
  patches on internals break on every refactor and pass when the code is wrong.
- **Every route gets negative tests.** Most security bugs are a missing 401/403/404.

## conftest.py

```python
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fakes import build_fake_container

SECRET = "test-secret-" + "x" * 32


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,          # ignore a developer's local .env
        app_env="test",
        jwt_secret=SECRET,
        jwt_issuer="test-issuer",
        jwt_audience="test-api",
        rate_limit_per_minute=60,
        rate_limit_burst=3,
    )


@pytest.fixture
def make_token(settings: Settings) -> Callable[..., str]:
    def _make(role: str | list[str] = "viewer", sub: str = "user-1", secret: str = SECRET, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": sub,
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": now,
            "exp": now + 600,
            settings.roles_claim: role if isinstance(role, list) else [role],
        }
        claims.update(overrides)
        return jwt.encode(claims, secret, algorithm="HS256")
    return _make


@pytest.fixture
def container(settings):
    return build_fake_container(settings)


@pytest.fixture
def client(settings, container) -> Iterator[TestClient]:
    app = create_app(settings, container)
    with TestClient(app) as c:      # `with` runs lifespan startup and shutdown
        yield c


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
```

`create_app(settings, container)` is why the factory takes those arguments: no
environment variables, no monkeypatching, and each test gets a fresh app.

## Fakes

```python
# tests/fakes.py
class FakeItemRepo:
    def __init__(self) -> None:
        self.items: dict[str, Item] = {}

    async def get_for_owner(self, item_id: str, owner_id: str) -> Item | None:
        item = self.items.get(item_id)
        return item if item and item.owner_id == owner_id else None


class FakeLLM:
    """Scripted answers keyed by a substring of the prompt; records every call."""

    def __init__(self, script: dict[str, str]) -> None:
        self.script = script
        self.calls: list[str] = []

    async def stream(self, prompt: str):
        self.calls.append(prompt)
        answer = next((v for k, v in self.script.items() if k in prompt.lower()), "no script")
        for word in answer.split(" "):
            yield word + " "
```

Recording calls lets you assert on what was *sent* to the dependency ("the prompt didn't
include another user's data"), not just what came back.

## Tests worth having for every API

```python
def test_health_sets_request_id_and_security_headers(client):
    r = client.get("/health", headers={"X-Request-ID": "req-12345678"})
    assert r.status_code == 200
    assert r.headers["x-request-id"] == "req-12345678"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_malformed_request_id_is_replaced(client):
    r = client.get("/health", headers={"X-Request-ID": "bad\nid"})
    assert r.headers["x-request-id"] != "bad\nid"


def test_requires_token(client):
    assert client.get("/v1/items").status_code == 401


def test_rejects_token_signed_with_other_key(client, make_token):
    r = client.get("/v1/items", headers=bearer(make_token(secret="wrong-" + "y" * 32)))
    assert r.status_code == 401


def test_rejects_expired_token(client, make_token):
    r = client.get("/v1/items", headers=bearer(make_token(exp=int(time.time()) - 120)))
    assert r.status_code == 401


def test_rejects_wrong_audience(client, make_token):
    r = client.get("/v1/items", headers=bearer(make_token(aud="other-api")))
    assert r.status_code == 401


def test_user_without_role_is_forbidden(client, make_token):
    r = client.get("/v1/items", headers=bearer(make_token(role=[])))
    assert r.status_code == 403


def test_admin_route_forbidden_to_viewer(client, make_token):
    assert client.get("/v1/admin/audit", headers=bearer(make_token("viewer"))).status_code == 403


def test_cannot_read_other_users_item(client, make_token):
    created = client.post("/v1/items", json={"name": "a"}, headers=bearer(make_token(sub="alice"))).json()
    r = client.get(f"/v1/items/{created['id']}", headers=bearer(make_token(sub="bob")))
    assert r.status_code == 404


def test_unknown_fields_rejected(client, make_token):
    r = client.post("/v1/items", json={"name": "a", "owner_id": "mallory"}, headers=bearer(make_token()))
    assert r.status_code == 422


def test_validation_error_does_not_echo_input(client, make_token):
    r = client.post("/v1/items", json={"name": "x" * 10_000}, headers=bearer(make_token()))
    assert r.status_code == 422
    assert "x" * 100 not in r.text


def test_rate_limit_returns_retry_after(client, make_token):
    h = bearer(make_token())
    codes = [client.post("/v1/expensive", json={}, headers=h).status_code for _ in range(5)]
    assert 429 in codes
```

## Unit tests for pure logic

Test services, policies and the rate limiter directly, without HTTP. Give time-dependent
code a `now` parameter instead of sleeping:

```python
def test_bucket_refills():
    rl = RateLimiter(per_minute=60, burst=1)
    assert rl.check("u", now=0.0)[0]
    assert not rl.check("u", now=0.1)[0]
    assert rl.check("u", now=1.1)[0]
```

## dependency_overrides

When a dependency isn't in the container (a function dependency from a library, or
`get_settings`), override it:

```python
app.dependency_overrides[get_current_user] = lambda: Principal("user-1", "admin")
```

Use this sparingly, for tests that aren't about auth. Auth tests should mint real tokens.
Clear overrides after the test (`app.dependency_overrides.clear()`) if the app is shared.

## Async tests

`TestClient` is enough for most tests, even of async routes. For tests that must `await`
(async fakes, concurrency), use `httpx.AsyncClient` with `ASGITransport`.
`ASGITransport` doesn't run lifespan, so wrap the app in `asgi_lifespan.LifespanManager`
or inject the container directly:

```python
import httpx
import pytest
from asgi_lifespan import LifespanManager


@pytest.fixture
async def aclient(settings, container):
    app = create_app(settings, container)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
```

Set `asyncio_mode = "auto"` in `[tool.pytest.ini_options]` so async tests and fixtures
need no decorator.

## Integration tests

Keep a small set that runs against real infrastructure (a Postgres container, the real
identity provider's JWKS in a staging tenant). Mark them (`@pytest.mark.integration`) and
skip unless the environment provides what they need, so the default `pytest` run stays
fast and offline.

## Contract tests

If a front end or another service depends on the API's shape, keep shared JSON fixtures
of requests and expected responses, and run them in both test suites. For OpenAPI,
commit the generated `openapi.json` and fail CI when it changes unexpectedly.
