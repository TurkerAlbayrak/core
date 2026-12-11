"""Database fixtures for integration tests.

A dedicated ``<db>_test`` database is recreated once per test session and migrated with
Alembic, so tests run against the real schema (constraints, triggers) rather than
``metadata.create_all``. Each test then runs inside a transaction that is rolled back,
so tests never see each other's data and need no cleanup.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import URL, make_url, pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_session
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import User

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
