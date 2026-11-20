"""SimulatedCrash failpoint registry and checkpoint hooks."""

from contextlib import contextmanager
from typing import Generator, Set

from app.core.errors import SimulatedCrash

_active_failpoints: Set[str] = set()


def enable_failpoint(name: str) -> None:
    _active_failpoints.add(name)


def disable_failpoint(name: str) -> None:
    _active_failpoints.discard(name)


def clear_failpoints() -> None:
    _active_failpoints.clear()


def check_failpoint(name: str) -> None:
    """Raises SimulatedCrash if named failpoint is active."""
    if name in _active_failpoints:
        raise SimulatedCrash(f"Simulated worker crash at failpoint: {name}")


@contextmanager
def failpoint(name: str) -> Generator[None, None, None]:
    """Context manager activating a named failpoint for testing."""
    enable_failpoint(name)
    try:
        yield
    finally:
        disable_failpoint(name)
