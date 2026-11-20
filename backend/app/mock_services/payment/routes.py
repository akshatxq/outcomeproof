"""Routes for standalone Mock Payment API."""

import asyncio
import uuid
from typing import List, Optional

from fastapi import APIRouter, Header, HTTPException, Response, status
from pydantic import BaseModel

from app.mock_services.common.faults import (
    FaultConfig,
    MockFaultType,
    get_active_fault,
    reset_faults,
    set_active_fault,
)
from app.mock_services.payment.models import (
    PaymentRecord,
    RefundRecord,
    RefundRequest,
    payment_store,
)
from app.recovery.failpoints import check_failpoint

router = APIRouter()
oracle_router = APIRouter(prefix="/oracle", tags=["Test-Only Oracle"])
test_control_router = APIRouter(prefix="/test-control", tags=["Test-Control"])


@router.get("/payments/{payment_id}", response_model=PaymentRecord)
def get_payment(payment_id: str):
    """Retrieve payment details, amount, and current list of refund IDs."""
    payment = payment_store.payments.get(payment_id)
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment '{payment_id}' not found.",
        )
    return payment


@router.get("/payments/{payment_id}/refunds/{refund_id}", response_model=RefundRecord)
def get_refund(payment_id: str, refund_id: str):
    """Readback verification endpoint for inspecting refund state."""
    refund = payment_store.refunds.get(refund_id)
    if not refund or refund.payment_id != payment_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Refund '{refund_id}' not found for payment '{payment_id}'.",
        )
    return refund


@router.get("/payments/{payment_id}/refunds", response_model=List[RefundRecord])
def list_refunds_for_payment(payment_id: str):
    """List all refunds currently recorded for a payment (used for baseline snapshots)."""
    payment = payment_store.payments.get(payment_id)
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment '{payment_id}' not found.",
        )
    return [
        payment_store.refunds[r_id] for r_id in payment.refund_ids if r_id in payment_store.refunds
    ]


@router.post("/payments/{payment_id}/refunds", status_code=status.HTTP_201_CREATED)
async def create_refund(
    payment_id: str,
    request: RefundRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    x_mock_fault: Optional[str] = Header(None, alias="X-Mock-Fault"),
):
    """Issue a refund with coordinated atomic idempotency and fault injection."""
    # 1. Determine active fault mode
    fault_type = MockFaultType(x_mock_fault) if x_mock_fault else get_active_fault().fault_type

    # 2. Phantom Success Fault
    # Invariant: Return HTTP 200 without persisting refund to storage or oracle!
    if fault_type == MockFaultType.PHANTOM_SUCCESS:
        return Response(
            content=(
                f'{{"refund_id":"ref_phantom_{uuid.uuid4().hex[:8]}",'
                f'"payment_id":"{payment_id}",'
                f'"amount":{request.amount},'
                f'"currency":"{request.currency}",'
                f'"status":"succeeded"}}'
            ),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    # 3. Process refund in unified critical section
    status_code, body_dict, is_new = payment_store.process_refund_atomic(
        payment_id=payment_id,
        amount=request.amount,
        currency=request.currency,
        external_reference=request.external_reference,
        idempotency_key=idempotency_key,
    )

    check_failpoint("after_api_side_effect")

    # 4. Lost-Response Fault Simulation
    # Invariant: The refund MUST be committed before dropping the response!
    if fault_type == MockFaultType.LOST_RESPONSE:
        # Induce server delay exceeding client timeout (e.g. 6.0 seconds)
        delay = get_active_fault().latency_seconds or 6.0
        await asyncio.sleep(delay)

    return Response(
        content=body_dict["content"],
        media_type="application/json",
        status_code=status_code,
    )


# ==============================================================================
# TEST-ONLY ORACLE ENDPOINTS (Strictly forbidden from production application code)
# ==============================================================================


@oracle_router.get("/payments/{payment_id}/refunds", response_model=List[RefundRecord])
def oracle_get_payment_refunds(payment_id: str):
    """Returns ground-truth committed refunds directly from internal storage."""
    with payment_store._lock:
        payment = payment_store.payments.get(payment_id)
        if not payment:
            raise HTTPException(status_code=404, detail="Payment not found in oracle")
        return [
            payment_store.refunds[r_id]
            for r_id in payment.refund_ids
            if r_id in payment_store.refunds
        ]


@oracle_router.get("/refunds/{refund_id}", response_model=RefundRecord)
def oracle_get_refund(refund_id: str):
    """Inspects ground truth for a single refund ID."""
    with payment_store._lock:
        refund = payment_store.refunds.get(refund_id)
        if not refund:
            raise HTTPException(status_code=404, detail="Refund not found in oracle")
        return refund


class SeedPaymentRequest(BaseModel):
    payment_id: str
    amount: float = 50.0
    currency: str = "USD"
    status: str = "captured"


@test_control_router.post("/seed")
def test_control_seed(req: SeedPaymentRequest):
    """Seeds a custom payment record for test isolation."""
    payment_store.payments[req.payment_id] = PaymentRecord(
        payment_id=req.payment_id,
        amount=req.amount,
        currency=req.currency,
        status=req.status,
        refund_ids=[],
    )
    return {"status": "seeded", "payment_id": req.payment_id}


class FaultRequest(RefundRequest.__base__):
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
    """Resets storage, idempotency tables, and faults between tests."""
    payment_store.reset()
    reset_faults()
    return {"status": "reset_successful"}
