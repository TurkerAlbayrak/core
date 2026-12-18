"""Redis client factory."""

from redis.asyncio import Redis


def create_redis(url: str, *, timeout_seconds: float, blocking_read_seconds: float = 0) -> Redis:
    """Create a Redis client. The connection is opened lazily on first command.

    A client that waits on blocking reads (XREADGROUP BLOCK) passes the longest wait as
    ``blocking_read_seconds``, so the socket timeout does not cut the wait short.
    """
    return Redis.from_url(
        url,
        socket_timeout=timeout_seconds + blocking_read_seconds,
        socket_connect_timeout=timeout_seconds,
        decode_responses=True,
    )


async def ping_redis(client: Redis) -> None:
    """Send PING; raises if Redis is unreachable."""
    await client.ping()
