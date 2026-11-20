"""Routes for standalone Mock Payment API."""

import asyncio
import uuid
from typing import List, Optional

from fastapi import APIRouter, Header, HTTPException, Response, status

from app.core.errors import IdempotencyConflictError
from app.mock_services.common.faults import MockFaultType, get_active_fault
from app.mock_services.common.idempotency import AtomicIdempotencyStore
from app.mock_services.payment.models import (
    PaymentRecord,
    RefundRecord,
    RefundRequest,
    payment_store,
)

router = APIRouter()
oracle_router = APIRouter(prefix="/oracle", tags=["Test-Only Oracle"])
test_control_router = APIRouter(prefix="/test-control", tags=["Test-Control"])

idempotency_store = AtomicIdempotencyStore()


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
    """Issue a refund with strict idempotency and fault injection."""
    payment = payment_store.payments.get(payment_id)
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment '{payment_id}' not found.",
        )

    # 1. Determine active fault mode (Header takes precedence over global test config)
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

    # 3. Atomic Idempotency Check (Must execute before side effect validation)
    payload_dict = {
        "payment_id": payment_id,
        "amount": request.amount,
        "currency": request.currency,
        "external_reference": request.external_reference,
    }

    try:
        existing_record, is_new = idempotency_store.get_or_set(idempotency_key, payload_dict)
    except IdempotencyConflictError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "IDEMPOTENCY_CONFLICT", "message": str(e)},
        ) from e

    if not is_new and existing_record:
        # Same key + same canonical payload: return original logical response
        return Response(
            content=existing_record.response_body["content"],
            media_type="application/json",
            status_code=existing_record.status_code,
        )

    # 4. Validation for new operations: Payment status, currency, and amount limits
    if payment.status != "captured":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot refund payment with status '{payment.status}'.",
        )

    if request.currency != payment.currency:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Currency mismatch: expected {payment.currency}, got {request.currency}.",
        )

    # Calculate already refunded amount
    already_refunded = sum(
        payment_store.refunds[r_id].amount
        for r_id in payment.refund_ids
        if r_id in payment_store.refunds
    )
    refundable_amount = payment.amount - already_refunded

    # Invariant: A pre-existing refund prevents any new refund
    if payment.refund_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "PRE_EXISTING_REFUND: Payment already has existing refunds. Operation ineligible."
            ),
        )

    if request.amount > refundable_amount:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Refund amount {request.amount} exceeds refundable balance {refundable_amount}."
            ),
        )

    # 5. Persist Refund
    refund_id = f"ref_{uuid.uuid4().hex[:12]}"
    refund_record = RefundRecord(
        refund_id=refund_id,
        payment_id=payment_id,
        amount=request.amount,
        currency=request.currency,
        external_reference=request.external_reference,
        idempotency_key=idempotency_key,
        status="succeeded",
    )

    with payment_store._lock:
        payment_store.refunds[refund_id] = refund_record
        payment.refund_ids.append(refund_id)

    response_body = refund_record.model_dump_json()

    # Commit to idempotency store atomically
    idempotency_store.commit(
        idempotency_key=idempotency_key,
        payload=payload_dict,
        status_code=status.HTTP_201_CREATED,
        response_body={"content": response_body},
        resource_id=refund_id,
    )

    # 6. Lost-Response Fault Simulation
    # Invariant: The refund MUST be committed before dropping the response!
    if fault_type == MockFaultType.LOST_RESPONSE:
        # Induce server delay far exceeding standard client timeout (e.g. 5 seconds)
        await asyncio.sleep(5.0)

    return Response(
        content=response_body,
        media_type="application/json",
        status_code=status.HTTP_201_CREATED,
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


@test_control_router.post("/reset")
def test_control_reset():
    """Resets storage and idempotency tables between tests."""
    payment_store.reset()
    idempotency_store.clear()
    return {"status": "reset_successful"}
