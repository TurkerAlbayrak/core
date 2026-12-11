"""Database engine factory."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_engine(url: str, *, timeout_seconds: float) -> AsyncEngine:
    """Create the async engine. Connections are opened lazily on first use."""
    return create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"timeout": timeout_seconds},
    )


async def ping_database(engine: AsyncEngine) -> None:
    """Run a trivial query; raises if the database is unreachable."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
