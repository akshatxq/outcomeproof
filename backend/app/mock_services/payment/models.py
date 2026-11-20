"""Payment service in-memory models and data store with coordinated atomic critical section."""

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.mock_services.common.idempotency import IdempotencyRecord, canonical_json_hash


class RefundRecord(BaseModel):
    refund_id: str
    payment_id: str
    amount: float
    currency: str
    external_reference: str
    idempotency_key: str
    status: str = "succeeded"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PaymentRecord(BaseModel):
    payment_id: str
    amount: float
    currency: str
    status: str  # "captured", "failed", "refunded"
    refund_ids: List[str] = Field(default_factory=list)
    has_pre_existing_refund: bool = False


class RefundRequest(BaseModel):
    amount: float = Field(gt=0, description="Amount to refund")
    currency: str = Field(min_length=3, max_length=3)
    external_reference: str = Field(description="Logical operation reference")


class PaymentStore:
    """Thread-safe ledger of payments and refunds with unified idempotency coordination."""

    def __init__(self):
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self.payments: Dict[str, PaymentRecord] = {}
        self.refunds: Dict[str, RefundRecord] = {}
        self.idempotency_records: Dict[str, IdempotencyRecord] = {}
        self.in_flight_keys: Dict[str, str] = {}  # idempotency_key -> canonical_hash
        self._seed_default_data()

    def _seed_default_data(self):
        # 1. Primary demo: clean payment with 0 pre-existing refunds
        self.payments["PAY-101"] = PaymentRecord(
            payment_id="PAY-101",
            amount=50.00,
            currency="USD",
            status="captured",
            refund_ids=[],
        )

        # 2. Pre-existing refund scenario: already has ref_pre_existing_001
        self.payments["PAY-PRE-REFUND"] = PaymentRecord(
            payment_id="PAY-PRE-REFUND",
            amount=75.00,
            currency="USD",
            status="captured",
            refund_ids=["ref_pre_existing_001"],
            has_pre_existing_refund=True,
        )
        self.refunds["ref_pre_existing_001"] = RefundRecord(
            refund_id="ref_pre_existing_001",
            payment_id="PAY-PRE-REFUND",
            amount=75.00,
            currency="USD",
            external_reference="legacy_refund_ref",
            idempotency_key="legacy_idem_key",
            status="succeeded",
        )

        # 3. Phantom success demo payment
        self.payments["PAY-PHANTOM"] = PaymentRecord(
            payment_id="PAY-PHANTOM",
            amount=30.00,
            currency="USD",
            status="captured",
            refund_ids=[],
        )

    def process_refund_atomic(
        self,
        payment_id: str,
        amount: float,
        currency: str,
        external_reference: str,
        idempotency_key: str,
    ) -> Tuple[int, Dict[str, Any], bool]:
        """Atomically validate idempotency, in-flight state, refundable balance, and persist refund.

        Returns:
            (status_code, response_body_dict, is_new_operation)
        """
        payload_dict = {
            "payment_id": payment_id,
            "amount": amount,
            "currency": currency,
            "external_reference": external_reference,
        }
        incoming_hash = canonical_json_hash(payload_dict)

        with self._lock:
            # 1. Wait if another thread is currently executing the same idempotency key
            while idempotency_key in self.in_flight_keys:
                if self.in_flight_keys[idempotency_key] != incoming_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "error": "IDEMPOTENCY_CONFLICT",
                            "message": (
                                f"Idempotency key '{idempotency_key}' "
                                "reused with mismatched payload."
                            ),
                        },
                    )
                self._condition.wait()

            # 2. Check if key was already committed
            if idempotency_key in self.idempotency_records:
                existing = self.idempotency_records[idempotency_key]
                if existing.payload_hash != incoming_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "error": "IDEMPOTENCY_CONFLICT",
                            "message": (
                                f"Idempotency key '{idempotency_key}' "
                                "reused with mismatched payload."
                            ),
                        },
                    )
                return existing.status_code, existing.response_body, False

            # 3. Reserve key for this in-flight execution
            self.in_flight_keys[idempotency_key] = incoming_hash

        # 4. Critical Section: Validation and Persistence under lock with guaranteed cleanup
        try:
            with self._lock:
                payment = self.payments.get(payment_id)
                if not payment:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Payment '{payment_id}' not found.",
                    )

                if payment.status != "captured":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot refund payment with status '{payment.status}'.",
                    )

                if currency != payment.currency:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Currency mismatch: expected {payment.currency}, got {currency}.",
                    )

                if payment.has_pre_existing_refund:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            "PRE_EXISTING_REFUND: Payment already has existing refunds. "
                            "Operation ineligible."
                        ),
                    )

                # Atomically compute and assert remaining refundable balance
                already_refunded = sum(
                    self.refunds[r_id].amount for r_id in payment.refund_ids if r_id in self.refunds
                )
                refundable_balance = payment.amount - already_refunded

                if amount > refundable_balance:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Refund amount {amount} exceeds "
                            f"refundable balance {refundable_balance}."
                        ),
                    )

                # Persist refund record
                refund_id = f"ref_{uuid.uuid4().hex[:12]}"
                refund_record = RefundRecord(
                    refund_id=refund_id,
                    payment_id=payment_id,
                    amount=amount,
                    currency=currency,
                    external_reference=external_reference,
                    idempotency_key=idempotency_key,
                    status="succeeded",
                )
                self.refunds[refund_id] = refund_record
                payment.refund_ids.append(refund_id)

                response_body_dict = {"content": refund_record.model_dump_json()}

                # Atomically commit to idempotency ledger
                self.idempotency_records[idempotency_key] = IdempotencyRecord(
                    payload_hash=incoming_hash,
                    status_code=status.HTTP_201_CREATED,
                    response_body=response_body_dict,
                    resource_id=refund_id,
                )

                return status.HTTP_201_CREATED, response_body_dict, True
        finally:
            # Guarantee key is released on success or failure, waking any waiting threads
            with self._lock:
                self.in_flight_keys.pop(idempotency_key, None)
                self._condition.notify_all()

    def reset(self):
        with self._lock:
            self.payments.clear()
            self.refunds.clear()
            self.idempotency_records.clear()
            self.in_flight_keys.clear()
            self._seed_default_data()


payment_store = PaymentStore()
