"""Routes for standalone Mock Order API."""

from fastapi import APIRouter, HTTPException, status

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
def update_order_status(order_id: str, request: UpdateOrderStatusRequest):
    """Update order status (e.g. from 'delivered' to 'refunded')."""
    with order_store._lock:
        order = order_store.orders.get(order_id)
        if not order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order '{order_id}' not found.",
            )
        order.status = request.status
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


@test_control_router.post("/reset")
def test_control_reset():
    """Resets order store to initial seed data."""
    order_store.reset()
    return {"status": "reset_successful"}
