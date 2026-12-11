# Streaming responses and background work

## Server-sent events (SSE)

SSE is the simplest way to stream tokens, progress or results to a browser: plain HTTP,
works through most proxies, and the client can use `fetch` with a stream reader
(`EventSource` can't send an `Authorization` header).

```python
import json
from collections.abc import AsyncIterator

from fastapi.responses import StreamingResponse


def sse(event: str, data: dict[str, object]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n".encode()


@router.post("/v1/answers")
async def answer(body: AskRequest, user: CurrentUser, c: ContainerDep) -> StreamingResponse:
    # Everything that can fail with a normal HTTP status (auth, validation, rate limit,
    # "conversation not found") happens HERE, before the stream starts.
    allowed, retry_after = c.limiter.check(user.subject)
    if not allowed:
        raise HTTPException(429, detail="rate limit exceeded", headers={"Retry-After": str(int(retry_after) + 1)})

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for chunk in c.llm.stream(body.question):
                yield sse("delta", {"text": chunk})
            yield sse("done", {})
        except Exception:
            log.exception("stream failed")
            yield sse("error", {"detail": "internal error", "request_id": request_id_var.get()})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},  # stop nginx buffering
    )
```

Rules that matter:

- **Once the first byte is sent, the status code is fixed at 200.** Do every check that
  should produce 4xx before returning the `StreamingResponse`, and report later failures
  as an `error` event the client understands.
- **Define a small, closed set of event names** (`delta`, `result`, `error`, `done`) and
  document them. Always end with `done` or `error`, so the client knows the stream
  finished rather than dropped.
- **Open per-stream resources inside the generator** (DB session, upstream client
  stream). Yield-dependencies may close before the generator runs.
- **Client disconnects** cancel the generator (Starlette raises `CancelledError` into it).
  Clean up in `finally`, and don't swallow `CancelledError`. Catch `Exception`, which
  doesn't include it.
- **Use pure-ASGI middleware.** `BaseHTTPMiddleware` buffers or breaks streaming in some
  versions and loses `contextvars`. See `security-and-observability.md`.
- Behind a proxy or load balancer, raise idle timeouts above your longest gap between
  events, or send a comment line (`: keep-alive\n\n`) every 15 seconds.

Testing an SSE endpoint: `TestClient` collects the whole body, so parse it.

```python
def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        events.append((fields["event"], json.loads(fields["data"])))
    return events
```

## Background work: pick the right tool

| Work | Use |
|---|---|
| Small and fast follow-up to a request (send an email, write an audit row), loss on crash acceptable | `BackgroundTasks` |
| Periodic housekeeping inside one process (purge a cache) | a task started in `lifespan` |
| Anything long, retried, scheduled, or that must survive a restart or deploy | a real queue: Celery, RQ, Dramatiq, arq, or a cloud queue |

### BackgroundTasks

```python
from fastapi import BackgroundTasks

@router.post("/v1/signup", status_code=201)
async def signup(body: SignupIn, tasks: BackgroundTasks, c: ContainerDep) -> UserOut:
    user = await svc.create_user(...)
    tasks.add_task(send_welcome_email, c.http, user.email)
    return UserOut.model_validate(user)
```

Tasks run in the same worker after the response is sent. They're lost if the process
dies, and a slow one holds a worker slot. Sync functions run in the threadpool, async
functions on the event loop. Don't pass a request-scoped DB session into them.

### Lifespan tasks

```python
@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    ...
    task = asyncio.create_task(janitor(app.state.container))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def janitor(c: Container) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            c.cache.purge_expired()
        except Exception:
            log.exception("janitor failed")   # keep the loop alive
```

With several workers or replicas, each runs its own copy. That's fine for local caches,
but wrong for "send the daily report". Use a scheduler or queue for anything that must run
exactly once.

## Timeouts

Put a timeout on every outbound call (`httpx.Timeout(10.0)`, DB statement timeouts,
LLM client timeouts) and around whole operations when needed:

```python
async with asyncio.timeout(15):      # Python 3.11+
    result = await c.db.run(query)
```

An API with no timeouts ends up with workers stuck waiting on a slow dependency.
