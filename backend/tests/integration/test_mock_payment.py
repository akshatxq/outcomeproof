"""Integration tests for standalone Mock Payment API."""

import asyncio

import httpx
import pytest


@pytest.mark.asyncio
async def test_payment_api_happy_path(payment_client):
    payload = {
        "amount": 50.00,
        "currency": "USD",
        "external_reference": "ref_workflow_001",
    }
    headers = {"Idempotency-Key": "idem_key_001"}

    resp = await payment_client.post(
        "/payments/PAY-101/refunds",
        json=payload,
        headers=headers,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["amount"] == 50.00
    assert data["currency"] == "USD"
    assert data["status"] == "succeeded"
    refund_id = data["refund_id"]

    # Verify standard readback endpoint
    readback = await payment_client.get(f"/payments/PAY-101/refunds/{refund_id}")
    assert readback.status_code == 200
    assert readback.json()["refund_id"] == refund_id

    # Verify via test-only oracle endpoint
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert oracle_resp.status_code == 200
    committed_refunds = oracle_resp.json()
    assert len(committed_refunds) == 1
    assert committed_refunds[0]["refund_id"] == refund_id


@pytest.mark.asyncio
async def test_payment_api_idempotency_exact_replay(payment_client):
    payload = {
        "amount": 25.00,
        "currency": "USD",
        "external_reference": "ref_workflow_replay",
    }
    headers = {"Idempotency-Key": "idem_key_replay"}

    # First request
    resp1 = await payment_client.post("/payments/PAY-101/refunds", json=payload, headers=headers)
    assert resp1.status_code == 201
    refund_id_1 = resp1.json()["refund_id"]

    # Identical replay with same key and canonical payload
    resp2 = await payment_client.post("/payments/PAY-101/refunds", json=payload, headers=headers)
    assert resp2.status_code == 201
    refund_id_2 = resp2.json()["refund_id"]

    # Assert exact same logical outcome returned
    assert refund_id_1 == refund_id_2

    # Assert oracle proves NO DUPLICATE refund was created
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    committed_refunds = oracle_resp.json()
    assert len(committed_refunds) == 1


@pytest.mark.asyncio
async def test_payment_api_idempotency_conflict(payment_client):
    headers = {"Idempotency-Key": "idem_key_conflict"}

    # First request: amount 20.00
    payload1 = {
        "amount": 20.00,
        "currency": "USD",
        "external_reference": "ref_conflict",
    }
    resp1 = await payment_client.post("/payments/PAY-101/refunds", json=payload1, headers=headers)
    assert resp1.status_code == 201

    # Second request: same key, but amount altered to 30.00
    payload2 = {
        "amount": 30.00,
        "currency": "USD",
        "external_reference": "ref_conflict",
    }
    resp2 = await payment_client.post("/payments/PAY-101/refunds", json=payload2, headers=headers)
    assert resp2.status_code == 409
    error_data = resp2.json()["detail"]
    assert error_data["error"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_payment_api_validation_rejections(payment_client):
    # 1. Currency mismatch
    resp = await payment_client.post(
        "/payments/PAY-101/refunds",
        json={"amount": 10.0, "currency": "EUR", "external_reference": "ref_err"},
        headers={"Idempotency-Key": "key_curr_err"},
    )
    assert resp.status_code == 400
    assert "Currency mismatch" in resp.json()["detail"]

    # 2. Over-refund (PAY-101 is $50.00)
    resp = await payment_client.post(
        "/payments/PAY-101/refunds",
        json={"amount": 999.0, "currency": "USD", "external_reference": "ref_err"},
        headers={"Idempotency-Key": "key_amt_err"},
    )
    assert resp.status_code == 400
    assert "exceeds refundable balance" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_pre_existing_refund_ineligibility(payment_client):
    """Assert payment with pre-existing refunds is rejected immediately."""
    resp = await payment_client.post(
        "/payments/PAY-PRE-REFUND/refunds",
        json={"amount": 10.0, "currency": "USD", "external_reference": "ref_pre_err"},
        headers={"Idempotency-Key": "key_pre_err"},
    )
    assert resp.status_code == 400
    assert "PRE_EXISTING_REFUND" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_lost_response_fault_simulation(payment_client):
    """Simulates lost response: server commits refund, then drops response.

    Invariant: Oracle proves refund was committed despite client timeout exception.
    """
    payload = {
        "amount": 50.00,
        "currency": "USD",
        "external_reference": "ref_lost_response",
    }
    headers = {
        "Idempotency-Key": "idem_lost_response",
        "X-Mock-Fault": "lost-response",
    }

    # Client-side timeout fires while server is awaiting response dispatch
    with pytest.raises((httpx.TimeoutException, TimeoutError)):
        await asyncio.wait_for(
            payment_client.post(
                "/payments/PAY-101/refunds",
                json=payload,
                headers=headers,
            ),
            timeout=0.2,
        )

    # Invariant: Query oracle independently to prove refund WAS committed before drop
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert oracle_resp.status_code == 200
    committed_refunds = oracle_resp.json()
    assert len(committed_refunds) == 1
    assert committed_refunds[0]["external_reference"] == "ref_lost_response"
    assert committed_refunds[0]["amount"] == 50.00


@pytest.mark.asyncio
async def test_phantom_success_fault_simulation(payment_client):
    """Simulates phantom success: server returns HTTP 200, but does NOT persist refund.

    Invariant: Oracle proves zero refunds exist in ground-truth database.
    """
    payload = {
        "amount": 30.00,
        "currency": "USD",
        "external_reference": "ref_phantom",
    }
    headers = {
        "Idempotency-Key": "idem_phantom",
        "X-Mock-Fault": "phantom-success",
    }

    resp = await payment_client.post(
        "/payments/PAY-PHANTOM/refunds",
        json=payload,
        headers=headers,
    )
    # Phantom success returns HTTP 200 OK
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "succeeded"
    assert "ref_phantom_" in data["refund_id"]

    # Invariant check: Query oracle independently to prove refund was NOT committed!
    oracle_resp = await payment_client.get("/oracle/payments/PAY-PHANTOM/refunds")
    assert oracle_resp.status_code == 200
    committed_refunds = oracle_resp.json()
    assert len(committed_refunds) == 0, "Phantom success must not persist refunds to oracle!"
