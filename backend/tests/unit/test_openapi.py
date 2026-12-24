import json
import subprocess
import sys

from flowcore.openapi import render


def test_document_is_stable_and_lists_the_api() -> None:
    document = json.loads(render())

    assert render() == render()
    assert "/api/v1/auth/login" in document["paths"]


def test_command_prints_only_the_document() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "flowcore.openapi"], capture_output=True, check=True
    )

    assert result.stdout.decode() == render()
