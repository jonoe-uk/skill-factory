# Authentication and authorization

## Contents
- Choosing the model
- Verifying tokens with PyJWT
- The Principal and role dependencies
- Ownership checks
- Issuing your own tokens (when you must)
- Password hashing
- Common mistakes

## Choosing the model

- **Use an identity provider** (Auth0, Entra ID, Cognito, Keycloak, Okta, ...) whenever
  you can. The API then only *verifies* RS256 access tokens against the provider's JWKS.
  It never sees passwords and has no signing key to leak.
- **Issue your own tokens** only when there is no provider. Then you own password
  storage, reset flows, lockout and key rotation; see the last sections.
- A browser front end usually holds tokens in a backend-for-frontend (server session,
  httpOnly cookie) and calls the API with `Authorization: Bearer`. Then the API needs no
  cookies and CORS can keep `allow_credentials=False`.

## Verifying tokens with PyJWT

```python
from __future__ import annotations

import time
from functools import lru_cache
from typing import Any

import jwt  # pip install "pyjwt[crypto]"
from fastapi import HTTPException, status

from app.config import Settings


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    # Caches keys; refetches on an unknown `kid`, which handles provider key rotation.
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def decode_token(token: str, settings: Settings) -> dict[str, Any]:
    options: Any = {"require": ["exp", "iat", "sub", "iss", "aud"]}
    try:
        if settings.jwks_url:
            key = _jwks_client(settings.jwks_url).get_signing_key_from_jwt(token).key
            algorithms = ["RS256"]
        else:  # dev/test only; Settings refuses this in production
            key = settings.jwt_secret.get_secret_value()
            algorithms = ["HS256"]
        claims = jwt.decode(
            token, key,
            algorithms=algorithms,          # a fixed list, never read from the token header
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options=options,
            leeway=30,                      # clock skew, in seconds
        )
    except jwt.ExpiredSignatureError as e:
        raise _unauthorized("token expired") from e
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as e:
        raise _unauthorized("invalid token") from e
    if time.time() - float(claims["iat"]) > settings.max_token_age_seconds + 30:
        raise _unauthorized("token too old")
    return claims
```

What each check protects against:

| Check | Without it |
|---|---|
| `algorithms=[...]` fixed | algorithm confusion: an attacker signs with HS256 using your *public* key as the secret |
| `audience` | a token minted for another API on the same provider works on yours |
| `issuer` | tokens from another tenant or provider are accepted |
| `require: [...]` | a token with no `exp` never expires; one with no `sub` has no identity |
| max age on `iat` | a long-lived token stolen once stays useful for its whole lifetime |

`PyJWKClient` fetches keys synchronously. It caches them, so this is rare, but if your
provider is slow, warm it in `lifespan` (`_jwks_client(url).get_signing_keys()`).

Log *why* a token was rejected at debug level if you need to; return only the generic
message to the client.

## The Principal and role dependencies

```python
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request, status

from app.config import Settings, get_settings
from app.observability import user_var

Role = Literal["viewer", "editor", "admin"]
ROLE_RANK: dict[Role, int] = {"viewer": 0, "editor": 1, "admin": 2}


@dataclass(frozen=True)
class Principal:
    subject: str
    role: Role
    email: str | None = None


def _effective_role(raw: object) -> Role | None:
    roles = [r for r in raw if isinstance(r, str)] if isinstance(raw, list) else []
    known = [r for r in ROLE_RANK if r in roles]
    return max(known, key=ROLE_RANK.__getitem__) if known else None


async def get_current_user(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Principal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("missing bearer token")
    claims = decode_token(token, settings)
    role = _effective_role(claims.get(settings.roles_claim))
    if role is None:
        # Authenticated, but not allowed to use this application.
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no application role assigned")
    email = claims.get("email")
    principal = Principal(str(claims["sub"]), role, email if isinstance(email, str) else None)
    user_var.set(principal.subject)   # appears on every log line for this request
    return principal


CurrentUser = Annotated[Principal, Depends(get_current_user)]


def require_role(minimum: Role):
    def _check(user: CurrentUser) -> Principal:
        if ROLE_RANK[user.role] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"{minimum} role required")
        return user
    return _check


EditorUser = Annotated[Principal, Depends(require_role("editor"))]
AdminUser = Annotated[Principal, Depends(require_role("admin"))]
```

Notes:

- Unknown roles in the token are ignored, and having none of the known roles is a 403.
  Never default a user to some role.
- You can use `fastapi.security.HTTPBearer` instead of parsing the header yourself; it
  adds the scheme to OpenAPI. Pass `auto_error=False` and raise your own 401, because by
  default it may answer 403 for a missing header (depending on the FastAPI version).
- For a router where every route needs a role, use
  `APIRouter(dependencies=[Depends(require_role("admin"))])` so a new route can't miss it.
  Keep the typed `AdminUser` parameter in handlers that need the principal.
- If permissions are finer than roles (per table, per column, per tenant), put them in a
  frozen policy object looked up by role (`POLICIES[principal.role]`) and check it in the
  service. One table of rules is far easier to audit than checks spread across handlers.

## Ownership checks

The most common real-world API flaw is not broken login. It's a correct login used to
read someone else's data (OWASP API1: broken object-level authorization).

```python
# Wrong: fetch by ID, then (maybe) compare.
item = await session.get(Item, item_id)

# Right: the owner is part of the query, so another user's row is simply not found.
stmt = select(Item).where(Item.id == item_id, Item.owner_id == user.subject)
item = (await session.execute(stmt)).scalar_one_or_none()
if item is None:
    raise HTTPException(404, detail="item not found")
```

Return 404 for "exists but not yours", so the API doesn't confirm which IDs exist. Use
random IDs (UUIDs) for anything user-facing, so IDs can't be enumerated either.
Admin routes that may see everything should be separate routes behind `AdminUser`, not a
branch inside the user route.

## Issuing your own tokens (when you must)

```python
from datetime import UTC, datetime, timedelta

def create_access_token(subject: str, role: Role, settings: Settings) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": subject,
        "roles": [role],
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=15),   # short; pair with a refresh flow
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")
```

- Keep access tokens short (5 to 15 minutes). Refresh tokens are opaque random strings
  (`secrets.token_urlsafe(32)`) stored *hashed* in the database, rotated on each use, and
  revocable.
- The signing secret is at least 32 random bytes from a secret store, never a default.
- Prefer an asymmetric key (RS256/EdDSA) if more than one service verifies tokens, so
  verifiers hold only the public key.

## Password hashing

```python
from pwdlib import PasswordHash  # pip install "pwdlib[argon2]"

password_hash = PasswordHash.recommended()   # Argon2id

hashed = password_hash.hash(plain)
ok = password_hash.verify(plain, hashed)
```

Hashing is deliberately slow and CPU-bound. In an `async def` login route, run it with
`await anyio.to_thread.run_sync(password_hash.verify, plain, hashed)` so it doesn't stall
the event loop. Rate-limit the login route by account and by IP. Return the same error
for "no such user" and "wrong password".

## Common mistakes

- `os.getenv("SECRET_KEY", "change-me")`: ships a known key. Fail at startup instead.
- `jwt.decode(token, key)` with no `algorithms`, or `options={"verify_signature": False}`.
- A role-check dependency left as a stub (`# TODO check role`) that returns the user.
  Write the test for the 403 before the dependency.
- Putting the role check in the handler body, then copying the handler without it.
- `python-jose`, `passlib`: replace with `PyJWT`, `pwdlib`.
- Long-lived (24h+) access tokens with no revocation.
