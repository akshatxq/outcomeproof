"""Payment service in-memory models and data store."""

import threading
from datetime import datetime, timezone
from typing import Dict, List

from pydantic import BaseModel, Field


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


class RefundRequest(BaseModel):
    amount: float = Field(gt=0, description="Amount to refund")
    currency: str = Field(min_length=3, max_length=3)
    external_reference: str = Field(description="Logical operation reference")


class PaymentStore:
    """Thread-safe ledger of payments and refunds."""

    def __init__(self):
        self._lock = threading.Lock()
        self.payments: Dict[str, PaymentRecord] = {}
        self.refunds: Dict[str, RefundRecord] = {}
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

    def reset(self):
        with self._lock:
            self.payments.clear()
            self.refunds.clear()
            self._seed_default_data()


payment_store = PaymentStore()
