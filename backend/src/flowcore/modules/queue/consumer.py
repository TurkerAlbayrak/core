"""A consumer-group reader that handles up to ``concurrency`` messages at a time.

Workers and orchestrators both read this way (05 §Worker yaşam döngüsü): read only as
many messages as there are free slots, handle each in its own task and ack it once the
handler returns. A handler that raises leaves its message pending; it is delivered
again after recovery claims it (Phase 3, day 11), so handlers must be idempotent.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

from flowcore.core.logging import get_logger
from flowcore.modules.queue.base import Delivery, TaskQueue

logger = get_logger(__name__)

type Handler = Callable[[Delivery], Awaitable[None]]

# How long to wait before reading again after the queue itself failed (e.g. Redis down).
RETRY_DELAY_SECONDS = 1.0


class Consumer:
    def __init__(
        self,
        queue: TaskQueue,
        handler: Handler,
        *,
        stream: str,
        group: str,
        name: str,
        concurrency: int = 10,
        block_ms: int = 2000,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be positive")
        self.queue = queue
        self.stream = stream
        self.group = group
        self.name = name
        self._handler = handler
        self._concurrency = concurrency
        self._block_ms = block_ms
        self._running: set[asyncio.Task[None]] = set()
        self._stopping = asyncio.Event()

    @property
    def in_flight(self) -> int:
        return len(self._running)

    def stop(self) -> None:
        """Handle no more messages; :meth:`run` returns within ``block_ms``.

        A read already waiting in the queue may still return messages. They are not
        handled and stay pending, so :meth:`drain` need not wait for :meth:`run`.
        """
        self._stopping.set()

    async def run(self) -> None:
        """Read and handle messages until :meth:`stop`; handlers may still be running."""
        stopped = asyncio.ensure_future(self._stopping.wait())
        has_group = False
        try:
            while not self._stopping.is_set():
                free = self._concurrency - len(self._running)
                if free <= 0:
                    await asyncio.wait({*self._running, stopped}, return_when="FIRST_COMPLETED")
                    continue
                try:
                    if not has_group:
                        await self.queue.ensure_group(self.stream, self.group)
                        has_group = True
                    deliveries = await self.queue.consume(
                        self.stream, self.group, self.name, count=free, block_ms=self._block_ms
                    )
                except Exception:
                    # E.g. Redis is down, also at startup: keep trying until stopped.
                    # It may have come back without its data, so check the group again.
                    has_group = False
                    logger.exception("queue_read_failed", stream=self.stream, consumer=self.name)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(asyncio.shield(stopped), RETRY_DELAY_SECONDS)
                    continue
                if self._stopping.is_set():
                    break
                for delivery in deliveries:
                    self._spawn(delivery)
        finally:
            stopped.cancel()

    async def drain(self) -> None:
        """Wait until every message being handled is done; none starts after :meth:`stop`."""
        while self._running:
            await asyncio.gather(*self._running, return_exceptions=True)

    def _spawn(self, delivery: Delivery) -> None:
        running = asyncio.create_task(self._handle(delivery))
        self._running.add(running)
        running.add_done_callback(self._running.discard)

    async def _handle(self, delivery: Delivery) -> None:
        try:
            await self._handler(delivery)
            await self.queue.ack(delivery.stream, self.group, delivery.id)
        except Exception:
            # Not acked: the message stays pending for recovery to deliver again.
            logger.exception(
                "message_handling_failed", stream=delivery.stream, delivery_id=delivery.id
            )
