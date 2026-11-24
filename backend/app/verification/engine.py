"""Independent readback postcondition verification and non-transactional final sweep."""

import uuid
from typing import Dict, List, Tuple, Union
from uuid import UUID

import httpx
from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.db.models.audit import AuditEvent
from app.db.models.enums import ExecutionStatus, VerificationStatus, WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.verification import VerificationResult
from app.db.models.workflow import Workflow
from app.operations.registry import registry
from app.recovery.failpoints import check_failpoint
from app.workers.fencing import transition_workflow_status


class VerificationEngine:
    """Evaluates postconditions independently via public read APIs and gates final completion."""

    @staticmethod
    async def verify_step(
        db: Session,
        op: Operation,
        client: httpx.AsyncClient,
        is_final_sweep: bool = False,
    ) -> VerificationStatus:
        """Issues an independent readback outside DB and records verification evidence."""
        spec = registry.get_spec(op.operation_type)

        # 1. External readback outside database transaction
        if op.execution_status == ExecutionStatus.PENDING:
            status = VerificationStatus.NOT_CHECKED
            observed_state = {"info": "Operation execution pending or not attempted"}
            evidence_ref = ""
        elif op.execution_status != ExecutionStatus.SUCCEEDED:
            status = VerificationStatus.UNRESOLVED
            observed_state = {"error": "Execution incomplete or failed"}
            evidence_ref = ""
        else:
            status, observed_state, evidence_ref = await spec.postcondition(op, client)

        check_failpoint("before_verification_persisted")

        # 2. Persist evidence in a short transaction under workflow row lock
        db.query(Workflow.id).filter_by(id=op.workflow_id).with_for_update().first()
        v_result = VerificationResult(
            id=uuid.uuid4(),
            operation_id=op.id,
            check_name=f"{op.operation_type}_readback",
            status=status,
            expected_state=op.expected_postcondition,
            observed_state=observed_state,
            evidence_reference=evidence_ref,
            is_final_sweep=is_final_sweep,
            checked_at=utc_now(),
        )
        db.add(v_result)
        op.verification_status = status
        v_event = AuditEvent(
            workflow_id=op.workflow_id,
            event_type="operation_verified",
            details={
                "operation_alias": op.operation_alias,
                "step_key": op.step_key,
                "verification_status": status.value,
                "is_final_sweep": is_final_sweep,
            },
            created_at=utc_now(),
        )
        db.add(v_event)
        db.commit()

        return status

    @staticmethod
    async def run_final_sweep_and_complete(
        db: Session,
        workflow_id: UUID,
        worker_id: str,
        lease_generation: int,
        client: Union[httpx.AsyncClient, Dict[str, httpx.AsyncClient]],
    ) -> WorkflowStatus:
        """Executes final verification sweep over all operations before allowing COMPLETED."""
        # Fetch current operations
        workflow = db.query(Workflow).filter_by(id=workflow_id).first()
        if not workflow:
            raise ValueError(f"Workflow {workflow_id} not found.")

        operations: List[Operation] = list(workflow.operations)

        # 1. Non-transactional external readbacks
        sweep_results: List[Tuple[Operation, VerificationStatus, dict, str]] = []
        for op in operations:
            if op.execution_status == ExecutionStatus.PENDING:
                status = VerificationStatus.NOT_CHECKED
                observed_state = {"info": "Operation blocked or not executed"}
                evidence_ref = ""
            elif op.execution_status != ExecutionStatus.SUCCEEDED:
                status = VerificationStatus.UNRESOLVED
                observed_state = {"error": "Execution incomplete or failed"}
                evidence_ref = ""
            else:
                spec = registry.get_spec(op.operation_type)
                op_client = (
                    client.get(op.operation_type, next(iter(client.values())))
                    if isinstance(client, dict)
                    else client
                )
                status, observed_state, evidence_ref = await spec.postcondition(op, op_client)
            sweep_results.append((op, status, observed_state, evidence_ref))

        # 2. Persist fresh final sweep evidence
        all_verified = True
        has_mismatch = False

        for op, status, observed_state, evidence_ref in sweep_results:
            if status != VerificationStatus.VERIFIED:
                all_verified = False
            if status == VerificationStatus.MISMATCH:
                has_mismatch = True

            v_result = VerificationResult(
                id=uuid.uuid4(),
                operation_id=op.id,
                check_name=f"{op.operation_type}_final_sweep",
                status=status,
                expected_state=op.expected_postcondition,
                observed_state=observed_state,
                evidence_reference=evidence_ref,
                is_final_sweep=True,
                checked_at=utc_now(),
            )
            db.add(v_result)
            op.verification_status = status

        db.commit()

        check_failpoint("before_final_status_computation")

        # 3. Short Fenced CAS Transaction for final status decision
        if all_verified:
            transition_workflow_status(
                db=db,
                workflow_id=workflow_id,
                worker_id=worker_id,
                lease_generation=lease_generation,
                expected_status=WorkflowStatus.RUNNING,
                new_status=WorkflowStatus.COMPLETED,
            )
            return WorkflowStatus.COMPLETED

        elif has_mismatch:
            transition_workflow_status(
                db=db,
                workflow_id=workflow_id,
                worker_id=worker_id,
                lease_generation=lease_generation,
                expected_status=WorkflowStatus.RUNNING,
                new_status=WorkflowStatus.FAILED,
                failure_reason="FINAL_SWEEP_MISMATCH",
            )
            return WorkflowStatus.FAILED

        else:
            transition_workflow_status(
                db=db,
                workflow_id=workflow_id,
                worker_id=worker_id,
                lease_generation=lease_generation,
                expected_status=WorkflowStatus.RUNNING,
                new_status=WorkflowStatus.NEEDS_ATTENTION,
                failure_reason="FINAL_SWEEP_UNRESOLVED",
            )
            return WorkflowStatus.NEEDS_ATTENTION
