"""Process identity and resource use."""

import sys

import pytest

from flowcore.core.process import ResourceMeter, process_name


def test_process_name_has_the_host_and_the_pid() -> None:
    host, pid = process_name().rsplit(":", 1)
    assert host
    assert int(pid) > 0


def test_cpu_percent_measures_the_time_since_the_previous_call() -> None:
    meter = ResourceMeter()
    sum(i * i for i in range(200_000))  # some CPU work

    assert meter.cpu_percent() >= 0
    assert meter.cpu_percent() >= 0


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_memory_is_measured_on_linux() -> None:
    memory = ResourceMeter.memory_bytes()
    assert memory is not None
    assert memory > 1_000_000


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="/proc exists on Linux")
def test_memory_is_unknown_without_proc() -> None:
    assert ResourceMeter.memory_bytes() is None
