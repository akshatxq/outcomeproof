"""Refund payment operation specification."""

from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import settings
from app.db.models.enums import VerificationStatus
from app.db.models.operation import Operation


class RefundOperationSpec:
    """Operation specification for issuing refunds against Mock Payment API."""

    spec_version: str = "1.0"

    def __init__(self, payment_api_url: str = settings.MOCK_PAYMENT_URL):
        self.payment_api_url = payment_api_url.rstrip("/")

    async def precondition(self, op: Operation, client: httpx.AsyncClient) -> bool:
        payment_id = op.arguments["payment_id"]
        resp = await client.get(f"{self.payment_api_url}/payments/{payment_id}")
        if resp.status_code != 200:
            return False
        data = resp.json()
        return data.get("status") == "captured"

    async def execute(
        self,
        op: Operation,
        client: httpx.AsyncClient,
        fault: Optional[str] = None,
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], str, Optional[str]]:
        payment_id = op.arguments["payment_id"]
        headers = {"Idempotency-Key": op.idempotency_key}
        if fault:
            headers["X-Mock-Fault"] = fault

        payload = {
            "amount": op.arguments["amount"],
            "currency": op.arguments["currency"],
            "external_reference": op.external_reference,
        }

        try:
            resp = await client.post(
                f"{self.payment_api_url}/payments/{payment_id}/refunds",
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
        """Reconciliation: Queries refunds, filters baseline IDs, matches reference."""
        payment_id = op.arguments["payment_id"]
        resp = await client.get(f"{self.payment_api_url}/payments/{payment_id}/refunds")
        if resp.status_code != 200:
            return None

        refunds = resp.json()
        baseline_ids = set()
        if op.baseline_snapshot and "refund_ids" in op.baseline_snapshot:
            baseline_ids = set(op.baseline_snapshot["refund_ids"])

        # Invariant: Permanently exclude pre-existing baseline refunds
        candidate_refunds = [
            r
            for r in refunds
            if r["refund_id"] not in baseline_ids
            and r.get("external_reference") == op.external_reference
            and r.get("amount") == op.arguments["amount"]
            and r.get("currency") == op.arguments["currency"]
        ]

        # Require unique candidate attribution
        if len(candidate_refunds) == 1:
            return candidate_refunds[0]

        return None

    async def postcondition(
        self,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> Tuple[VerificationStatus, Dict[str, Any], str]:
        """Independent readback of standard read endpoint: /payments/{id}/refunds/{refund_id}."""
        payment_id = op.arguments["payment_id"]
        refund_id = op.external_resource_id
        if not refund_id:
            # Cannot read without resource ID -> check via list
            existing = await self.find_existing_effect(op, client)
            if existing:
                refund_id = existing["refund_id"]
                op.external_resource_id = refund_id
            else:
                return (
                    VerificationStatus.MISMATCH,
                    {"error": "refund_not_found"},
                    f"{self.payment_api_url}/payments/{payment_id}/refunds",
                )

        url = f"{self.payment_api_url}/payments/{payment_id}/refunds/{refund_id}"
        resp = await client.get(url)
        if resp.status_code != 200:
            return VerificationStatus.MISMATCH, {"status_code": resp.status_code}, url

        data = resp.json()
        expected = op.expected_postcondition
        is_match = (
            data.get("status") == expected.get("refund_status")
            and data.get("amount") == expected.get("amount")
            and data.get("currency") == expected.get("currency")
        )

        status = VerificationStatus.VERIFIED if is_match else VerificationStatus.MISMATCH
        return status, data, url
