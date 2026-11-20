"""Operation specification protocol and registry."""

from typing import Any, Dict, Optional, Protocol, Tuple

import httpx

from app.db.models.enums import VerificationStatus
from app.db.models.operation import Operation


class OperationSpec(Protocol):
    """Specification defining deterministic behavior of an approved operation."""

    spec_version: str

    async def precondition(self, op: Operation, client: httpx.AsyncClient) -> bool:
        """Deterministic check that must pass before execution."""
        ...

    async def execute(
        self,
        op: Operation,
        client: httpx.AsyncClient,
        fault: Optional[str] = None,
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], str, Optional[str]]:
        """Invokes external API with stable key returning (status, body, outcome, error)."""
        ...

    async def find_existing_effect(
        self,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> Optional[Dict[str, Any]]:
        """Queries external API to reconcile an existing side effect after timeout or ambiguity."""
        ...

    async def postcondition(
        self,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> Tuple[VerificationStatus, Dict[str, Any], str]:
        """Independent readback of target state returning (status, state, evidence_ref)."""
        ...


class OperationRegistry:
    """Registry mapping operation_type to its specification."""

    def __init__(self):
        self._specs: Dict[str, OperationSpec] = {}

    def register(self, operation_type: str, spec: OperationSpec) -> None:
        self._specs[operation_type] = spec

    def get_spec(self, operation_type: str) -> OperationSpec:
        if operation_type not in self._specs:
            raise KeyError(f"OperationSpec not registered for operation_type: {operation_type}")
        return self._specs[operation_type]


registry = OperationRegistry()
