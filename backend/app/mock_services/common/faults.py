"""Fault injection configuration and management for mock services."""

from enum import Enum
from typing import Optional

from pydantic import BaseModel


class MockFaultType(str, Enum):
    """Supported fault injection modes."""

    NONE = "none"
    LOST_RESPONSE = "lost-response"  # Side effect committed, response dropped/delayed
    PHANTOM_SUCCESS = "phantom-success"  # Returns HTTP 200, but side effect NOT committed
    CONNECTION_ERROR = "connection-error"
    LATENCY_SPIKE = "latency-spike"
    INTERNAL_ERROR = "internal-error"


class FaultConfig(BaseModel):
    fault_type: MockFaultType = MockFaultType.NONE
    latency_seconds: float = 0.0
    target_payment_id: Optional[str] = None
    target_order_id: Optional[str] = None


# Global test-controllable fault config
_active_fault_config = FaultConfig()


def get_active_fault() -> FaultConfig:
    return _active_fault_config


def set_active_fault(config: FaultConfig) -> None:
    global _active_fault_config
    _active_fault_config = config


def reset_faults() -> None:
    global _active_fault_config
    _active_fault_config = FaultConfig()
