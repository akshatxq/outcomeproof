"""Durable operation execution, attempt logging, and reconciliation engine."""

import uuid
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.db.models.attempt import OperationAttempt
from app.db.models.audit import AuditEvent
from app.db.models.enums import ExecutionStatus, VerificationStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.mock_services.common.logging_utils import sanitize_headers
from app.operations.registry import registry
from app.operations.specs.order_status import OrderStatusOperationSpec
from app.operations.specs.refund import RefundOperationSpec
from app.recovery.failpoints import check_failpoint

# Register default specs
registry.register("refund_payment", RefundOperationSpec())
registry.register("update_order_status", OrderStatusOperationSpec())


class OperationExecutor:
    """Executes operations durably, capturing pre-call snapshots and reconciling failures."""

    @staticmethod
    async def prepare_preconditions_and_baseline(
        db: Session,
        op: Operation,
        client: httpx.AsyncClient,
    ) -> bool:
        """Runs spec precondition and captures baseline snapshot before execution."""
        spec = registry.get_spec(op.operation_type)
        if not await spec.precondition(op, client):
            return False

        # Capture pre-call baseline for refunds
        if op.operation_type == "refund_payment" and not op.baseline_snapshot:
            payment_id = op.arguments["payment_id"]
            try:
                resp = await client.get(
                    f"{RefundOperationSpec().payment_api_url}/payments/{payment_id}/refunds",
                    timeout=5.0,
                )
            except (httpx.TimeoutException, httpx.RequestError):
                return False

            if resp.status_code != 200:
                return False

            try:
                refund_data = resp.json()
            except (ValueError, TypeError):
                return False

            if not isinstance(refund_data, list):
                return False

            existing_ids = []
            seen_ids = set()
            for r in refund_data:
                if not isinstance(r, dict):
                    return False
                refund_id = r.get("refund_id")
                if not refund_id or not isinstance(refund_id, str) or not refund_id.strip():
                    return False
                if refund_id in seen_ids:
                    return False
                seen_ids.add(refund_id)
                existing_ids.append(refund_id)

            op.baseline_snapshot = {"refund_ids": existing_ids}
            db.commit()

        return True

    @staticmethod
    async def execute_step(
        db: Session,
        op: Operation,
        client: httpx.AsyncClient,
        fault: Optional[str] = None,
    ) -> None:
        """Executes an operation attempt, logs metadata, and reconciles timeouts."""
        # 1. Skip if already verified (partial recovery invariant)
        if op.verification_status == VerificationStatus.VERIFIED:
            return

        spec = registry.get_spec(op.operation_type)

        # 2. Prepare baseline snapshot in a short transaction
        preconditions_met = await OperationExecutor.prepare_preconditions_and_baseline(
            db, op, client
        )
        if not preconditions_met:
            db.query(Workflow.id).filter_by(id=op.workflow_id).with_for_update().first()
            op.execution_status = ExecutionStatus.FAILED
            finish_event = AuditEvent(
                workflow_id=op.workflow_id,
                event_type="operation_executed",
                details={
                    "operation_alias": op.operation_alias,
                    "step_key": op.step_key,
                    "execution_status": ExecutionStatus.FAILED.value,
                    "outcome": "precondition_failed",
                },
                created_at=utc_now(),
            )
            db.add(finish_event)
            db.commit()
            return

        # 3. Mark operation IN_PROGRESS under workflow row lock
        db.query(Workflow.id).filter_by(id=op.workflow_id).with_for_update().first()
        op.execution_status = ExecutionStatus.IN_PROGRESS
        attempt_no = len(op.attempts) + 1
        started_at = utc_now()
        start_event = AuditEvent(
            workflow_id=op.workflow_id,
            event_type="operation_started",
            details={
                "operation_alias": op.operation_alias,
                "step_key": op.step_key,
                "attempt_no": attempt_no,
            },
            created_at=started_at,
        )
        db.add(start_event)
        db.commit()

        # 4. Dispatch HTTP Call outside DB transaction
        status_code, response_body, outcome, error_msg = await spec.execute(op, client, fault=fault)
        finished_at = utc_now()

        check_failpoint("after_response_received")

        # 5. Record attempt and evaluate outcome in short transaction under workflow row lock
        db.query(Workflow.id).filter_by(id=op.workflow_id).with_for_update().first()
        attempt = OperationAttempt(
            id=uuid.uuid4(),
            operation_id=op.id,
            attempt_no=attempt_no,
            request_url=f"/{op.operation_type}",
            request_headers=sanitize_headers({"Idempotency-Key": op.idempotency_key}),
            request_body=op.arguments,
            response_status=status_code,
            response_body=response_body,
            outcome=outcome,
            error_message=error_msg,
            started_at=started_at,
            finished_at=finished_at,
        )
        db.add(attempt)

        # 6. Evaluate execution outcome vs ambiguity
        if outcome == "response_received" and status_code in (200, 201):
            op.execution_status = ExecutionStatus.SUCCEEDED
            if response_body and "refund_id" in response_body:
                op.external_resource_id = response_body["refund_id"]
        else:
            # Ambiguous outcome or timeout: mark UNKNOWN and attempt reconciliation
            op.execution_status = ExecutionStatus.UNKNOWN
            db.commit()

            existing_effect = await spec.find_existing_effect(op, client)
            db.query(Workflow.id).filter_by(id=op.workflow_id).with_for_update().first()
            if existing_effect:
                # Invariant: Reconciliation sets execution success, NOT verification success
                op.execution_status = ExecutionStatus.SUCCEEDED
                if "refund_id" in existing_effect:
                    op.external_resource_id = existing_effect["refund_id"]

        finish_event = AuditEvent(
            workflow_id=op.workflow_id,
            event_type="operation_executed",
            details={
                "operation_alias": op.operation_alias,
                "step_key": op.step_key,
                "execution_status": op.execution_status.value,
                "outcome": outcome,
                "attempt_no": attempt_no,
            },
            created_at=finished_at,
        )
        db.add(finish_event)
        db.commit()
