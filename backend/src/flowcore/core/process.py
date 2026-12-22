"""Identity and resource use of the running process."""

import mmap
import os
import socket
import time
from pathlib import Path


def process_name() -> str:
    """Names this process as a queue consumer and in node runs' ``worker_id``."""
    return f"{socket.gethostname()}:{os.getpid()}"


class ResourceMeter:
    """CPU and memory use of this process, for heartbeats; no extra dependency."""

    def __init__(self) -> None:
        self._last_wall = time.monotonic()
        self._last_cpu = time.process_time()

    def cpu_percent(self) -> float:
        """CPU time used since the previous call, as a share of one core."""
        wall, cpu = time.monotonic(), time.process_time()
        elapsed = wall - self._last_wall
        used = cpu - self._last_cpu
        self._last_wall, self._last_cpu = wall, cpu
        return round(100 * used / elapsed, 1) if elapsed > 0 else 0.0

    @staticmethod
    def memory_bytes() -> int | None:
        """Resident memory on Linux (where FlowCore runs in containers); ``None`` elsewhere."""
        try:
            resident_pages = int(Path("/proc/self/statm").read_text().split()[1])
        except (OSError, IndexError, ValueError):
            return None
        return resident_pages * mmap.PAGESIZE
