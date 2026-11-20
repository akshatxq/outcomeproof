"""Routes for standalone Mock Order API."""

import asyncio
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel

from app.mock_services.common.faults import (
    FaultConfig,
    MockFaultType,
    get_active_fault,
    reset_faults,
    set_active_fault,
)
from app.mock_services.order.models import OrderRecord, UpdateOrderStatusRequest, order_store

router = APIRouter()
oracle_router = APIRouter(prefix="/oracle", tags=["Test-Only Oracle"])
test_control_router = APIRouter(prefix="/test-control", tags=["Test-Control"])


@router.get("/orders/{order_id}", response_model=OrderRecord)
def get_order(order_id: str):
    """Fetch order details to derive payment ID, amount, and currency."""
    order = order_store.orders.get(order_id)
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order '{order_id}' not found.",
        )
    return order


@router.patch("/orders/{order_id}/status", response_model=OrderRecord)
async def update_order_status(
    order_id: str,
    request: UpdateOrderStatusRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_mock_fault: Optional[str] = Header(None, alias="X-Mock-Fault"),
):
    """Update order status with logical operation reference and fault injection."""
    fault_type = MockFaultType(x_mock_fault) if x_mock_fault else get_active_fault().fault_type
    if fault_type == MockFaultType.INTERNAL_ERROR:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Injected order service failure",
        )

    with order_store._lock:
        order = order_store.orders.get(order_id)
        if not order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order '{order_id}' not found.",
            )
        order.status = request.status
        if request.external_reference:
            order.external_reference = request.external_reference
        if idempotency_key:
            order.idempotency_key = idempotency_key

    if fault_type == MockFaultType.LOST_RESPONSE:
        delay = get_active_fault().latency_seconds or 6.0
        await asyncio.sleep(delay)

    return order


# ==============================================================================
# TEST-ONLY ORACLE ENDPOINTS (Strictly forbidden from production application code)
# ==============================================================================


@oracle_router.get("/orders/{order_id}", response_model=OrderRecord)
def oracle_get_order(order_id: str):
    """Inspects ground-truth order record directly from internal store."""
    with order_store._lock:
        order = order_store.orders.get(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Order not found in oracle")
        return order


class SeedOrderRequest(BaseModel):
    order_id: str
    payment_id: str
    amount: float = 50.0
    currency: str = "USD"
    status: str = "delivered"


@test_control_router.post("/seed")
def test_control_seed(req: SeedOrderRequest):
    """Seeds a custom order record for test isolation."""
    order_store.orders[req.order_id] = OrderRecord(
        order_id=req.order_id,
        payment_id=req.payment_id,
        amount=req.amount,
        currency=req.currency,
        status=req.status,
    )
    return {"status": "seeded", "order_id": req.order_id}


class FaultRequest(BaseModel):
    fault_type: str = "none"
    latency_seconds: float = 0.0
    target_payment_id: Optional[str] = None
    target_order_id: Optional[str] = None


@test_control_router.post("/fault")
def test_control_set_fault(req: FaultRequest):
    """Sets active fault mode across process boundaries."""
    set_active_fault(
        FaultConfig(
            fault_type=MockFaultType(req.fault_type),
            latency_seconds=req.latency_seconds,
            target_payment_id=req.target_payment_id,
            target_order_id=req.target_order_id,
        )
    )
    return {"status": "fault_set", "fault": req.fault_type}


@test_control_router.post("/reset")
def test_control_reset():
    """Resets order store and faults between tests."""
    order_store.reset()
    reset_faults()
    return {"status": "reset_successful"}
