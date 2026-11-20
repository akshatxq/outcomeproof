"""Unit tests for atomic idempotency store and payload hashing."""

import pytest

from app.core.errors import IdempotencyConflictError
from app.mock_services.common.idempotency import (
    AtomicIdempotencyStore,
    canonical_json_hash,
)


def test_canonical_json_hash_invariance():
    """Assert dictionary key ordering does not alter hash."""
    payload_a = {"amount": 50.0, "currency": "USD", "ref": "abc"}
    payload_b = {"currency": "USD", "ref": "abc", "amount": 50.0}

    assert canonical_json_hash(payload_a) == canonical_json_hash(payload_b)


def test_idempotency_store_replay_and_conflict():
    store = AtomicIdempotencyStore()
    payload = {"payment_id": "PAY-101", "amount": 50.0, "currency": "USD"}

    # 1. First attempt: is_new is True
    record, is_new = store.get_or_set("key_123", payload)
    assert is_new is True
    assert record is None

    # Commit record
    store.commit(
        idempotency_key="key_123",
        payload=payload,
        status_code=201,
        response_body={"status": "succeeded", "refund_id": "ref_999"},
        resource_id="ref_999",
    )

    # 2. Identical replay: returns original record
    cached_record, is_new_replay = store.get_or_set("key_123", payload)
    assert is_new_replay is False
    assert cached_record.status_code == 201
    assert cached_record.resource_id == "ref_999"

    # 3. Conflicting payload: same key, different amount -> raises IdempotencyConflictError
    conflicting_payload = {"payment_id": "PAY-101", "amount": 999.0, "currency": "USD"}
    with pytest.raises(IdempotencyConflictError):
        store.get_or_set("key_123", conflicting_payload)
