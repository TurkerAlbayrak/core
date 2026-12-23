"""Database fixtures for integration tests.

A dedicated ``<db>_test`` database is recreated once per test session and migrated with
Alembic, so tests run against the real schema (constraints, triggers) rather than
``metadata.create_all``. Each test then runs inside a transaction that is rolled back,
so tests never see each other's data and need no cleanup.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import URL, make_url, pool, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_session
from flowcore.core.redis import create_redis
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import Base, User

BACKEND_DIR = Path(__file__).resolve().parents[2]


async def _recreate_database(admin_url: URL, name: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            await connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await engine.dispose()


def alembic_config(database_url: str) -> Config:
    config = Config(BACKEND_DIR / "alembic.ini")
    # configparser treats % as interpolation syntax.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["configure_logging"] = False
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    admin_url = make_url(Settings(environment=Environment.TEST).database_url)
    test_url = admin_url.set(database=f"{admin_url.database}_test")
    assert test_url.database is not None

    asyncio.run(_recreate_database(admin_url, test_url.database))
    url = test_url.render_as_string(hide_password=False)
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    # NullPool: asyncpg connections belong to one event loop, and each test has its own.
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Session bound to an outer transaction that is always rolled back.

    ``create_savepoint`` turns the code under test's own commit/rollback calls into
    savepoint operations, so even committing code leaves nothing behind.
    """
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()


async def _open(engine: AsyncEngine) -> list[str]:
    """The last statement of every connection that is inside a transaction."""
    query = text(
        "SELECT state || ': ' || query FROM pg_stat_activity WHERE datname = current_database()"
        " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
    )
    async with engine.connect() as connection:
        return list((await connection.scalars(query)).all())


@pytest.fixture
async def committing_sessions(
    engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions that really commit, each on its own connection.

    The ``session`` fixture keeps a test inside one transaction, where row locks and
    unique-index races can never show up. Tests of concurrent behaviour open several of
    these sessions instead; every table is emptied afterwards.
    """
    yield async_sessionmaker(engine, expire_on_commit=False)
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        # A transaction the test left open would block this forever: fail and name it instead.
        await connection.execute(text("SET LOCAL lock_timeout = '10s'"))
        try:
            await connection.execute(text(f"TRUNCATE {tables} CASCADE"))
        except DBAPIError as exc:
            raise AssertionError(f"Transactions left open: {await _open(engine)}") from exc


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    # Longer than any block_ms a test passes to a blocking read.
    client = create_redis(Settings(environment=Environment.TEST).redis_url, timeout_seconds=10)
    yield client
    await client.aclose()


@pytest.fixture
async def key_prefix(redis: Redis) -> AsyncIterator[str]:
    """A namespace for the test's Redis keys; they are deleted afterwards.

    Tests share one Redis database with each other and with a local dev stack, so every
    key a test creates starts with this prefix.
    """
    prefix = f"fc-test:{uuid.uuid4().hex[:12]}"
    yield prefix
    keys = [key async for key in redis.scan_iter(match=f"{prefix}:*")]
    if keys:
        await redis.delete(*keys)


async def wait_until_blocked(engine: AsyncEngine, count: int = 1) -> None:
    """Return once ``count`` other connections wait for a lock in this database (max 5 s).

    Asking PostgreSQL is deterministic, unlike sleeping and hoping the other task has
    reached its lock by then.
    """
    query = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with engine.connect() as connection:
        for _ in range(500):
            if await connection.scalar(query) >= count:
                return
            await asyncio.sleep(0.01)
    raise AssertionError(f"Expected {count} connection(s) waiting for a lock")


@pytest.fixture
def db_app(session: AsyncSession) -> FastAPI:
    """Application whose requests all share the test's rolled-back session."""
    app = create_app(Settings(_env_file=None, environment=Environment.TEST))

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = override_session
    return app


@pytest.fixture
def auth_headers(db_app: FastAPI) -> Callable[[User], dict[str, str]]:
    """Build an ``Authorization`` header for a user without going through login."""
    settings: Settings = db_app.state.settings

    def build(user: User) -> dict[str, str]:
        token, _ = create_access_token(
            user.id,
            secret=settings.jwt_secret.get_secret_value(),
            ttl_seconds=settings.access_token_ttl_seconds,
        )
        return {"Authorization": f"Bearer {token}"}

    return build


@pytest.fixture
async def api_client(db_app: FastAPI) -> AsyncIterator[AsyncClient]:
    # Async client in the test's event loop, so requests can use the test session.
    transport = ASGITransport(app=db_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
