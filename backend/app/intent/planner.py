"""Deterministic operation plan expansion with backend order hydration."""

import httpx
from fastapi import status

from app.core.config import settings
from app.core.errors import OutcomeProofError
from app.intent.schemas import OperationPlan, OperationTemplate, SupportedIntent, ValidatedIntent


class OperationPlanningError(OutcomeProofError):
    """Raised when an approved operation plan cannot be constructed."""

    def __init__(self, message: str, code: str = "PLANNING_ERROR"):
        super().__init__(message=message, code=code)


class OperationPlanner:
    """Builds backend-owned, deterministic operation plans by querying authoritative services."""

    def __init__(self, order_api_url: str = settings.MOCK_ORDER_URL):
        self.order_api_url = order_api_url.rstrip("/")

    async def build_plan(
        self,
        validated_intent: ValidatedIntent,
        client: httpx.AsyncClient,
    ) -> OperationPlan:
        """Fetches authoritative order details and maps validated intent to approved template."""
        if validated_intent.intent != SupportedIntent.REFUND_ORDER:
            raise OperationPlanningError(
                f"Cannot build plan for unsupported intent: {validated_intent.intent}"
            )

        # 1. Authoritative Preflight Read from Order API
        url = f"{self.order_api_url}/orders/{validated_intent.order_id}"
        try:
            resp = await client.get(url)
        except Exception as e:
            raise OperationPlanningError(f"Failed to connect to Order service at {url}: {e}") from e

        if resp.status_code == status.HTTP_404_NOT_FOUND:
            raise OperationPlanningError(f"Order '{validated_intent.order_id}' does not exist.")

        if resp.status_code != status.HTTP_200_OK:
            raise OperationPlanningError(
                f"Order service returned error {resp.status_code}: {resp.text}"
            )

        order_data = resp.json()
        payment_id = order_data.get("payment_id")
        amount = order_data.get("amount")
        currency = order_data.get("currency")
        order_status = order_data.get("status")

        if not payment_id or amount is None or not currency:
            raise OperationPlanningError(
                "Incomplete order record: missing payment_id, amount, or currency."
            )

        if amount <= 0:
            raise OperationPlanningError(f"Invalid order amount {amount} for refund.")

        if order_status == "refunded":
            raise OperationPlanningError(
                f"Order '{validated_intent.order_id}' is already marked as refunded."
            )

        # 2. Construct Fixed 2-Step Side-Effect Operation Template
        # Step 1: refund_payment (Payment API)
        op_1 = OperationTemplate(
            step_key="refund_payment",
            operation_type="refund_payment",
            spec_version="1.0",
            operation_alias="op_1",
            arguments={
                "payment_id": payment_id,
                "amount": float(amount),
                "currency": currency,
            },
            expected_postcondition={
                "refund_status": "succeeded",
                "payment_id": payment_id,
                "amount": float(amount),
                "currency": currency,
            },
        )

        # Step 2: update_order_status (Order API)
        op_2 = OperationTemplate(
            step_key="update_order_status",
            operation_type="update_order_status",
            spec_version="1.0",
            operation_alias="op_2",
            arguments={
                "order_id": validated_intent.order_id,
                "status": "refunded",
            },
            expected_postcondition={
                "order_status": "refunded",
                "order_id": validated_intent.order_id,
            },
        )

        return OperationPlan(
            workflow_intent=validated_intent.intent,
            order_id=validated_intent.order_id,
            payment_id=payment_id,
            amount=float(amount),
            currency=currency,
            operations=[op_1, op_2],
        )
