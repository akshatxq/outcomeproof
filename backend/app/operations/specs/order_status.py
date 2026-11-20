"""Order status update operation specification."""

from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import settings
from app.db.models.enums import VerificationStatus
from app.db.models.operation import Operation


class OrderStatusOperationSpec:
    """Operation specification for updating order status against Mock Order API."""

    spec_version: str = "1.0"

    def __init__(self, order_api_url: str = settings.MOCK_ORDER_URL):
        self.order_api_url = order_api_url.rstrip("/")

    async def precondition(self, op: Operation, client: httpx.AsyncClient) -> bool:
        order_id = op.arguments["order_id"]
        resp = await client.get(f"{self.order_api_url}/orders/{order_id}")
        return resp.status_code == 200

    async def execute(
        self,
        op: Operation,
        client: httpx.AsyncClient,
        fault: Optional[str] = None,
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], str, Optional[str]]:
        order_id = op.arguments["order_id"]
        payload = {
            "status": op.arguments["status"],
            "external_reference": op.external_reference,
        }
        headers = {"Idempotency-Key": op.idempotency_key}
        if fault:
            headers["X-Mock-Fault"] = fault

        try:
            resp = await client.patch(
                f"{self.order_api_url}/orders/{order_id}/status",
                json=payload,
                headers=headers,
                timeout=0.5 if fault == "lost-response" else 5.0,
            )
            return resp.status_code, resp.json(), "response_received", None
        except httpx.TimeoutException as e:
            return None, None, "timeout", str(e)
        except Exception as e:
            return None, None, "connection_error", str(e)

    async def find_existing_effect(
        self,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> Optional[Dict[str, Any]]:
        """Reconciliation: Establishes attribution using both status and external_reference."""
        order_id = op.arguments["order_id"]
        resp = await client.get(f"{self.order_api_url}/orders/{order_id}")
        if resp.status_code != 200:
            return None

        order_data = resp.json()
        # Invariant: Attribute order status ONLY if both status and external_reference match
        if (
            order_data.get("status") == op.arguments["status"]
            and order_data.get("external_reference") == op.external_reference
        ):
            return order_data

        return None

    async def postcondition(
        self,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> Tuple[VerificationStatus, Dict[str, Any], str]:
        """Independent readback of standard read endpoint: /orders/{order_id}."""
        order_id = op.arguments["order_id"]
        url = f"{self.order_api_url}/orders/{order_id}"
        resp = await client.get(url)
        if resp.status_code != 200:
            return VerificationStatus.MISMATCH, {"status_code": resp.status_code}, url

        data = resp.json()
        expected = op.expected_postcondition
        is_match = data.get("status") == expected.get("order_status") and data.get(
            "order_id"
        ) == expected.get("order_id")

        status = VerificationStatus.VERIFIED if is_match else VerificationStatus.MISMATCH
        return status, data, url
