# Database: async SQLAlchemy 2.0

## Engine and sessions

Create the engine once in `lifespan` (see `app-and-config.md`) and dispose it on
shutdown.

```python
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

engine = create_async_engine(
    settings.database_url.get_secret_value(),   # e.g. postgresql+asyncpg://...
    pool_size=10,
    max_overflow=10,
    pool_pre_ping=True,        # drop dead connections after a DB restart or idle timeout
    pool_recycle=1800,
)
sessions = async_sessionmaker(engine, expire_on_commit=False)
```

`expire_on_commit=False` matters in async code: otherwise touching an attribute after
commit triggers a lazy load, which raises `MissingGreenlet` outside an await.

## Session per request

```python
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends


async def get_session(c: ContainerDep) -> AsyncIterator[AsyncSession]:
    async with c.sessions() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.post("", response_model=ItemOut, status_code=201)
async def create_item(body: ItemCreate, user: CurrentUser, session: SessionDep) -> ItemOut:
    item = Item(owner_id=user.subject, **body.model_dump())
    session.add(item)
    await session.commit()
    return ItemOut.model_validate(item)
```

Commit explicitly in the route or service that changes data. Avoid committing
automatically in the dependency's teardown: when that teardown runs relative to sending
the response has changed between FastAPI versions, and a failed commit there may not
reach the client as an error.

Don't use a yield-dependency's session inside a `StreamingResponse` generator or a
background task. The dependency may already have closed it. Open a new session inside the
generator or task with `async with c.sessions() as session:`.

## Models

```python
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Item(Base):
    __tablename__ = "items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
```

- Timestamps are timezone-aware and set by the database, so every replica agrees.
  Never `default=datetime.utcnow` (deprecated and naive).
- Index the columns you filter on, especially `owner_id` / `tenant_id`.

## Queries

```python
from sqlalchemy import select
from sqlalchemy.orm import selectinload

stmt = (
    select(Item)
    .where(Item.owner_id == owner_id)
    .order_by(Item.created_at.desc())
    .limit(limit)
    .offset(offset)
)
items = (await session.scalars(stmt)).all()

# Load relationships up front; lazy loading doesn't work in async.
stmt = select(Order).options(selectinload(Order.lines)).where(Order.id == order_id)
```

- Always cap list endpoints: `limit: Annotated[int, Query(ge=1, le=100)] = 20`. Use
  keyset pagination (`where(created_at < cursor)`) for large tables.
- Never build SQL from strings with user input. Use the expression API or bound
  parameters: `text("... where id = :id").bindparams(id=item_id)`.
- Catch `IntegrityError` on unique constraints and return 409, rather than checking first
  and inserting second (that has a race).

## Response models from ORM objects

```python
from pydantic import BaseModel, ConfigDict

class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    created_at: datetime
```

`ItemOut.model_validate(item)` copies only the listed fields, so new ORM columns (an
internal flag, a password hash) don't leak into responses.

## Migrations

Use Alembic. Generate with `alembic revision --autogenerate -m "..."`, then **read the
generated file**: autogenerate misses renames (it emits drop + add) and some type changes.
Run migrations as a separate deploy step (`alembic upgrade head`), not in app startup,
so several replicas starting together don't race.

## Sync drivers

If the only driver is sync (some ODBC or vendor drivers), that's fine:

- make the data-access functions plain `def` and call them with
  `await anyio.to_thread.run_sync(fn, *args)`, or
- make the route a plain `def`; FastAPI runs it in its threadpool (40 threads by
  default).

What you must not do is call a sync driver directly from `async def`.

## Testing

Run tests against the same database engine as production (a disposable Postgres
container via Docker or `testcontainers`), not SQLite, which differs in types,
constraints and locking. Wrap each test in a transaction that's rolled back, or recreate
the schema per test session. See `testing.md`.
