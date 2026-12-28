"""A consumer-group reader that handles up to ``concurrency`` messages at a time.

Workers and orchestrators both read this way (05 §Worker yaşam döngüsü): read only as
many messages as there are free slots, handle each in its own task and ack it once the
handler returns. A handler that raises leaves its message pending, so handlers must be
idempotent: :class:`Recovery` delivers it again.

A consumer may read several streams in priority order: it takes what the first one
holds before looking at the next, and waits for new messages only on the last one.
Every :data:`FAIR_EVERY`-th read starts at the second stream, so a busy first stream
cannot starve the others.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass

from flowcore.core.logging import get_logger
from flowcore.modules.queue.base import Delivery, Pending, TaskQueue

logger = get_logger(__name__)

type Handler = Callable[[Delivery], Awaitable[None]]

# How long to wait before reading again after the queue itself failed (e.g. Redis down).
RETRY_DELAY_SECONDS = 1.0
FAIR_EVERY = 10
_PENDING_PAGE = 100  # pending messages recovery reads at a time


@dataclass(frozen=True, slots=True)
class Recovery:
    """Taking over the messages of consumers that stopped without acking them.

    Every ``interval_seconds`` the consumer looks at the group's messages that have been
    pending for ``min_idle_ms`` and claims those whose consumer ``alive`` does not
    report as running, plus its own ones it is not handling (left by an earlier process
    with the same name, or by a handler that raised). A message of a consumer that is
    alive is never taken, however long its handler runs.
    """

    alive: Callable[[Collection[str]], Awaitable[set[str]]]
    min_idle_ms: int = 15_000
    interval_seconds: float = 5.0


class Consumer:
    def __init__(
        self,
        queue: TaskQueue,
        handler: Handler,
        *,
        streams: Sequence[str],
        group: str,
        name: str,
        concurrency: int = 10,
        block_ms: int = 2000,
        recovery: Recovery | None = None,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be positive")
        if not streams:
            raise ValueError("a consumer needs at least one stream")
        self.queue = queue
        self.streams = tuple(streams)
        self.group = group
        self.name = name
        self._handler = handler
        self._concurrency = concurrency
        self._block_ms = block_ms
        self._recovery = recovery
        self._next_recovery = 0.0  # monotonic time; the first pass runs at once
        self._reads = 0
        self._running: set[asyncio.Task[None]] = set()
        self._handling: set[tuple[str, str]] = set()  # (stream, id) of running handlers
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
        has_groups = False
        try:
            while not self._stopping.is_set():
                free = self._concurrency - len(self._running)
                if free <= 0:
                    await asyncio.wait({*self._running, stopped}, return_when="FIRST_COMPLETED")
                    continue
                try:
                    if not has_groups:
                        for stream in self.streams:
                            await self.queue.ensure_group(stream, self.group)
                        has_groups = True
                    deliveries = await self._recover(free) or await self._read(free)
                except Exception:
                    # E.g. Redis is down, also at startup: keep trying until stopped.
                    # It may have come back without its data, so check the groups again.
                    has_groups = False
                    logger.exception("queue_read_failed", streams=self.streams, consumer=self.name)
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
            # Tasks forget themselves in a callback. Waiting for tasks that are all done does
            # not let the event loop run it, and this loop would never end.
            await asyncio.sleep(0)

    async def _read(self, free: int) -> list[Delivery]:
        order = self.streams
        self._reads += 1
        if len(order) > 1 and self._reads % FAIR_EVERY == 0:
            order = (*order[1:], order[0])
        for position, stream in enumerate(order):
            last = position == len(order) - 1
            deliveries = await self.queue.consume(
                stream, self.group, self.name, count=free, block_ms=self._block_ms if last else 0
            )
            if deliveries:
                return deliveries
        return []

    async def _recover(self, free: int) -> list[Delivery]:
        recovery = self._recovery
        if recovery is None or time.monotonic() < self._next_recovery:
            return []
        self._next_recovery = time.monotonic() + recovery.interval_seconds
        claimed: list[Delivery] = []
        for stream in self.streams:
            wanted = free - len(claimed)
            if wanted <= 0:
                break
            abandoned = await self._abandoned(stream, recovery, wanted)
            taken = await self.queue.claim(
                stream, self.group, self.name, abandoned, min_idle_ms=recovery.min_idle_ms
            )
            for delivery in taken:
                logger.warning(
                    "message_reclaimed",
                    stream=stream,
                    delivery_id=delivery.id,
                    deliveries=delivery.deliveries,
                    consumer=self.name,
                )
            claimed.extend(taken)
        return claimed

    async def _abandoned(self, stream: str, recovery: Recovery, wanted: int) -> list[Pending]:
        """Up to ``wanted`` pending messages nobody is handling any more.

        Reads every page if it has to: the oldest messages may all belong to long tasks
        of running consumers, with those of a dead one behind them.
        """
        found: list[Pending] = []
        after: str | None = None
        while len(found) < wanted:
            page = await self.queue.pending(
                stream,
                self.group,
                min_idle_ms=recovery.min_idle_ms,
                count=_PENDING_PAGE,
                after=after,
            )
            others = {entry.consumer for entry in page} - {self.name}
            alive = await recovery.alive(others) if others else set()
            found += [
                entry
                for entry in page
                if not self._is_mine_and_running(stream, entry) and entry.consumer not in alive
            ]
            if len(page) < _PENDING_PAGE:
                break
            after = page[-1].id
        return found[:wanted]

    def _is_mine_and_running(self, stream: str, entry: Pending) -> bool:
        return entry.consumer == self.name and (stream, entry.id) in self._handling

    def _spawn(self, delivery: Delivery) -> None:
        key = (delivery.stream, delivery.id)
        self._handling.add(key)
        running = asyncio.create_task(self._handle(delivery))
        self._running.add(running)

        def done(task: asyncio.Task[None]) -> None:
            self._running.discard(task)
            self._handling.discard(key)

        running.add_done_callback(done)

    async def _handle(self, delivery: Delivery) -> None:
        try:
            await self._handler(delivery)
            await self.queue.ack(delivery.stream, self.group, delivery.id)
        except Exception:
            # Not acked: the message stays pending for recovery to deliver again.
            logger.exception(
                "message_handling_failed", stream=delivery.stream, delivery_id=delivery.id
            )
