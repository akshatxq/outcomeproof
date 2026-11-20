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


# ==============================================================================
# AUDIT REGRESSION TESTS
# ==============================================================================


@pytest.mark.asyncio
async def test_concurrent_identical_requests_same_idempotency_key(payment_client):
    """Regression Test 1: Simultaneous requests with same key produce exactly one refund."""
    payload = {
        "amount": 50.00,
        "currency": "USD",
        "external_reference": "ref_concurrent_same",
    }
    headers = {"Idempotency-Key": "idem_concurrent_same"}

    # Issue 5 simultaneous requests with identical payload and key
    tasks = [
        payment_client.post("/payments/PAY-101/refunds", json=payload, headers=headers)
        for _ in range(5)
    ]
    responses = await asyncio.gather(*tasks)

    # All responses must succeed
    status_codes = [r.status_code for r in responses]
    assert all(code == 201 for code in status_codes)

    # All responses must return the identical refund_id
    refund_ids = {r.json()["refund_id"] for r in responses}
    assert len(refund_ids) == 1, f"Multiple refund IDs generated: {refund_ids}"

    # Oracle must verify that exactly 1 refund was committed
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert oracle_resp.status_code == 200
    committed_refunds = oracle_resp.json()
    assert len(committed_refunds) == 1


@pytest.mark.asyncio
async def test_concurrent_different_keys_over_refund(payment_client):
    """Regression Test 2: Concurrent requests with different keys never exceed balance."""
    # PAY-101 has $50.00 balance. Request A = $35.00, Request B = $35.00
    payload_a = {"amount": 35.00, "currency": "USD", "external_reference": "ref_over_a"}
    payload_b = {"amount": 35.00, "currency": "USD", "external_reference": "ref_over_b"}

    tasks = [
        payment_client.post(
            "/payments/PAY-101/refunds",
            json=payload_a,
            headers={"Idempotency-Key": "key_over_a"},
        ),
        payment_client.post(
            "/payments/PAY-101/refunds",
            json=payload_b,
            headers={"Idempotency-Key": "key_over_b"},
        ),
    ]
    responses = await asyncio.gather(*tasks)

    status_codes = sorted([r.status_code for r in responses])
    # Exactly one must succeed (201) and one must be rejected (400)
    assert status_codes == [201, 400]

    # The rejected response must clearly state balance exceeded
    err_resp = next(r for r in responses if r.status_code == 400)
    assert "exceeds refundable balance" in err_resp.json()["detail"]

    # Oracle verifies total committed is $35.00 (not $70.00)
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert oracle_resp.status_code == 200
    committed = oracle_resp.json()
    assert len(committed) == 1
    assert committed[0]["amount"] == 35.00


@pytest.mark.asyncio
async def test_retry_after_failed_request(payment_client):
    """Regression Test 3: Failed request does not leave key permanently locked."""
    invalid_payload = {
        "amount": 999.00,  # Exceeds $50.00 balance
        "currency": "USD",
        "external_reference": "ref_failed_attempt",
    }
    headers = {"Idempotency-Key": "key_retry_after_fail"}

    # 1. First attempt fails validation
    resp1 = await payment_client.post(
        "/payments/PAY-101/refunds",
        json=invalid_payload,
        headers=headers,
    )
    assert resp1.status_code == 400

    # 2. Key is not locked: Corrected retry with same key succeeds
    valid_payload = {
        "amount": 50.00,
        "currency": "USD",
        "external_reference": "ref_failed_attempt",
    }
    resp2 = await payment_client.post(
        "/payments/PAY-101/refunds",
        json=valid_payload,
        headers=headers,
    )
    assert resp2.status_code == 201
    assert resp2.json()["amount"] == 50.00

    # Oracle verifies committed refund
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1


@pytest.mark.asyncio
async def test_real_http_lost_response_fault(live_payment_tcp_server):
    """Regression Test 4: Real HTTP over local TCP port with lost-response timeout."""
    async with httpx.AsyncClient(base_url=live_payment_tcp_server) as client:
        payload = {
            "amount": 50.00,
            "currency": "USD",
            "external_reference": "ref_real_tcp_lost",
        }
        headers = {
            "Idempotency-Key": "idem_real_tcp_lost",
            "X-Mock-Fault": "lost-response",
        }

        # Client times out over real network socket
        with pytest.raises((httpx.TimeoutException, TimeoutError)):
            await client.post(
                "/payments/PAY-101/refunds",
                json=payload,
                headers=headers,
                timeout=0.2,
            )

        # Independent oracle readback confirms refund committed on server
        oracle_resp = await client.get("/oracle/payments/PAY-101/refunds")
        assert oracle_resp.status_code == 200
        committed = oracle_resp.json()
        assert len(committed) == 1
        assert committed[0]["external_reference"] == "ref_real_tcp_lost"
        assert committed[0]["amount"] == 50.00
