"""Integration tests for standalone Mock Order API."""

import pytest


@pytest.mark.asyncio
async def test_order_api_lookup(order_client):
    resp = await order_client.get("/orders/ORD-101")
    assert resp.status_code == 200
    data = resp.json()
    assert data["order_id"] == "ORD-101"
    assert data["payment_id"] == "PAY-101"
    assert data["amount"] == 50.00
    assert data["currency"] == "USD"
    assert data["status"] == "delivered"


@pytest.mark.asyncio
async def test_order_api_status_update(order_client):
    # Update status to refunded
    update_resp = await order_client.patch(
        "/orders/ORD-101/status",
        json={"status": "refunded"},
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["status"] == "refunded"

    # Verify standard readback
    get_resp = await order_client.get("/orders/ORD-101")
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] == "refunded"

    # Verify oracle
    oracle_resp = await order_client.get("/oracle/orders/ORD-101")
    assert oracle_resp.status_code == 200
    assert oracle_resp.json()["status"] == "refunded"


@pytest.mark.asyncio
async def test_order_api_not_found(order_client):
    resp = await order_client.get("/orders/ORD-NON-EXISTENT")
    assert resp.status_code == 404
