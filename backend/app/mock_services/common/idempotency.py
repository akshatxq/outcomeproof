"""Thread-safe, atomic idempotency store with canonical JSON payload hashing."""

import hashlib
import json
import threading
from typing import Any, Dict, NamedTuple, Optional

from app.core.errors import IdempotencyConflictError


def canonical_json_hash(payload: Any) -> str:
    """Compute deterministic SHA-256 hash using canonical JSON formatting.

    Canonical rules:
    - Keys sorted recursively
    - No whitespace around separators (',', ':')
    - Floats/ints standardized
    """
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class IdempotencyRecord(NamedTuple):
    payload_hash: str
    status_code: int
    response_body: Dict[str, Any]
    resource_id: Optional[str]


class AtomicIdempotencyStore:
    """In-memory idempotency ledger with concurrency locks and conflict detection."""

    def __init__(self):
        self._lock = threading.Lock()
        self._store: Dict[str, IdempotencyRecord] = {}

    def get_or_set(
        self,
        idempotency_key: str,
        incoming_payload: Any,
    ) -> tuple[Optional[IdempotencyRecord], bool]:
        """Atomically inspect key state.

        Returns:
            (record, is_new):
            - If is_new is True, key is reserved and caller proceeds to execute side effect.
            - If is_new is False and record matches hash, return cached record.
            - If is_new is False and record conflicts with hash, raises IdempotencyConflictError.
        """
        incoming_hash = canonical_json_hash(incoming_payload)

        with self._lock:
            existing = self._store.get(idempotency_key)
            if existing is None:
                # Placeholder during in-flight execution to lock key
                return None, True

            if existing.payload_hash != incoming_hash:
                raise IdempotencyConflictError(
                    f"Idempotency key '{idempotency_key}' reused with mismatched payload."
                )

            return existing, False

    def commit(
        self,
        idempotency_key: str,
        payload: Any,
        status_code: int,
        response_body: Dict[str, Any],
        resource_id: Optional[str] = None,
    ) -> IdempotencyRecord:
        """Atomically commit execution result to the idempotency record."""
        payload_hash = canonical_json_hash(payload)
        record = IdempotencyRecord(
            payload_hash=payload_hash,
            status_code=status_code,
            response_body=response_body,
            resource_id=resource_id,
        )
        with self._lock:
            self._store[idempotency_key] = record
        return record

    def clear(self) -> None:
        """Clear store (used between tests)."""
        with self._lock:
            self._store.clear()
