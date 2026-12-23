"""Identity of the running process."""

import os
import socket


def process_name() -> str:
    """Names this process as a queue consumer and in node runs' ``worker_id``."""
    return f"{socket.gethostname()}:{os.getpid()}"
