"""Order service in-memory models and data store."""

import threading
from typing import Dict, Optional

from pydantic import BaseModel, Field


class OrderRecord(BaseModel):
    order_id: str
    payment_id: str
    amount: float
    currency: str
    status: str  # "delivered", "refunded", "cancelled"
    external_reference: Optional[str] = None
    idempotency_key: Optional[str] = None


class UpdateOrderStatusRequest(BaseModel):
    status: str = Field(description="Target order status (e.g. 'refunded')")
    external_reference: Optional[str] = Field(None, description="Logical operation reference")


class OrderStore:
    """Thread-safe ledger of orders."""

    def __init__(self):
        self._lock = threading.Lock()
        self.orders: Dict[str, OrderRecord] = {}
        self._seed_default_data()

    def _seed_default_data(self):
        # 1. Primary demo order
        self.orders["ORD-101"] = OrderRecord(
            order_id="ORD-101",
            payment_id="PAY-101",
            amount=50.00,
            currency="USD",
            status="delivered",
        )

        # 2. Pre-existing refund order
        self.orders["ORD-PRE-REFUND"] = OrderRecord(
            order_id="ORD-PRE-REFUND",
            payment_id="PAY-PRE-REFUND",
            amount=75.00,
            currency="USD",
            status="delivered",
        )

        # 3. Phantom success demo order
        self.orders["ORD-PHANTOM"] = OrderRecord(
            order_id="ORD-PHANTOM",
            payment_id="PAY-PHANTOM",
            amount=30.00,
            currency="USD",
            status="delivered",
        )

    def reset(self):
        with self._lock:
            self.orders.clear()
            self._seed_default_data()


order_store = OrderStore()
