"""Print the OpenAPI document: ``python -m flowcore.openapi``.

The frontend generates its types from it (ADR-0011). Needs no database or Redis.
"""

import json
import sys

from flowcore.config import Environment, Settings
from flowcore.main import create_app


def render() -> str:
    """The document as stable JSON, so that the same API always gives the same text."""
    schema = create_app(Settings(environment=Environment.TEST)).openapi()
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    # Bytes, not text: Windows would otherwise use the ANSI code page and CRLF.
    sys.stdout.buffer.write(render().encode())
