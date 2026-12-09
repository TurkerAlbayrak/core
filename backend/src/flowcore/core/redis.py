"""Redis client factory."""

from redis.asyncio import Redis


def create_redis(url: str, *, timeout_seconds: float) -> Redis:
    """Create a Redis client. The connection is opened lazily on first command."""
    return Redis.from_url(
        url,
        socket_timeout=timeout_seconds,
        socket_connect_timeout=timeout_seconds,
        decode_responses=True,
    )


async def ping_redis(client: Redis) -> None:
    """Send PING; raises if Redis is unreachable."""
    await client.ping()
