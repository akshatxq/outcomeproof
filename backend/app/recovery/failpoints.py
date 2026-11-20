"""SimulatedCrash failpoint registry and checkpoint hooks."""

import os
import sys
import time
from contextlib import contextmanager
from typing import Generator, Set

from app.core.errors import SimulatedCrash

_active_failpoints: Set[str] = set()
_pause_failpoints: Set[str] = set()


def enable_failpoint(name: str) -> None:
    _active_failpoints.add(name)


def disable_failpoint(name: str) -> None:
    _active_failpoints.discard(name)


def enable_pause_failpoint(name: str) -> None:
    _pause_failpoints.add(name)


def disable_pause_failpoint(name: str) -> None:
    _pause_failpoints.discard(name)


def clear_failpoints() -> None:
    _active_failpoints.clear()
    _pause_failpoints.clear()


def check_failpoint(name: str) -> None:
    """Raises SimulatedCrash or pauses if named failpoint is active."""
    env_pause = os.environ.get("OUTCOMEPROOF_PAUSE_FAILPOINT")
    if name in _pause_failpoints or env_pause == name:
        sys.stdout.write(f"\n[FAILPOINT:PAUSED:{name}]\n")
        sys.stdout.flush()
        while True:
            time.sleep(0.1)

    env_crash = os.environ.get("OUTCOMEPROOF_CRASH_FAILPOINT")
    if name in _active_failpoints or env_crash == name:
        raise SimulatedCrash(f"Simulated worker crash at failpoint: {name}")


@contextmanager
def failpoint(name: str) -> Generator[None, None, None]:
    """Context manager activating a named failpoint for testing."""
    enable_failpoint(name)
    try:
        yield
    finally:
        disable_failpoint(name)
