"""Workflow runner coordinating durable execution, verification, reporting, and recovery."""

from typing import Dict, Optional, Union
from uuid import UUID

import httpx
from sqlalchemy.orm import Session

from app.core.errors import SimulatedCrash
from app.db.base import utc_now
from app.db.models.audit import AuditEvent
from app.db.models.enums import ExecutionStatus, VerificationStatus, WorkflowStatus
from app.db.models.workflow import Workflow
from app.execution.executor import OperationExecutor
from app.recovery.failpoints import check_failpoint
from app.verification.claim_report import (
    compile_execution_observations,
    process_and_persist_claims,
)
from app.verification.engine import VerificationEngine
from app.workers.worker import Worker


class WorkflowRunner:
    """Orchestrates an end-to-end workflow execution lifecycle with crash failpoint checks."""

    @staticmethod
    async def run_workflow(
        db: Session,
        workflow_id: UUID,
        worker_id: str,
        lease_generation: int,
        clients: Union[httpx.AsyncClient, Dict[str, httpx.AsyncClient]],
        fault: Optional[str] = None,
        worker: Optional[Worker] = None,
    ) -> WorkflowStatus:
        """Runs the workflow steps, verification, claim reporting, and final sweep.

        Invariants:
        - If SimulatedCrash occurs, worker stops heartbeats but leaves lease and status
          intact in DB.
        - Never re-executes an already-verified operation.
        - Reconciles UNKNOWN operations before deciding whether retry is safe.
        - Final completion CAS is gated on all operations reaching VERIFIED.
        """
        try:
            workflow = db.query(Workflow).filter_by(id=workflow_id).first()
            if not workflow:
                raise ValueError(f"Workflow {workflow_id} not found.")

            operations = list(workflow.operations)

            # Failpoint 1: after_intent_persisted
            # If operations have been planned and saved, but none have run yet
            if operations and all(
                op.execution_status == ExecutionStatus.PENDING for op in operations
            ):
                check_failpoint("after_intent_persisted")

            for idx, op in enumerate(operations):
                # Invariant: Skip already-verified operations (partial recovery)
                if op.verification_status == VerificationStatus.VERIFIED:
                    continue

                # Prerequisite check: A dependent operation must execute only if
                # its immediate prerequisite has both SUCCEEDED and been VERIFIED.
                if idx > 0:
                    prior_op = operations[idx - 1]
                    if (
                        prior_op.execution_status != ExecutionStatus.SUCCEEDED
                        or prior_op.verification_status != VerificationStatus.VERIFIED
                    ):
                        # Block current and subsequent operations immediately
                        db.query(Workflow.id).filter_by(id=workflow_id).with_for_update().first()
                        block_event = AuditEvent(
                            workflow_id=workflow_id,
                            event_type="operation_blocked",
                            details={
                                "operation_alias": op.operation_alias,
                                "step_key": op.step_key,
                                "prerequisite_step": prior_op.step_key,
                                "prerequisite_execution_status": prior_op.execution_status.value,
                                "prerequisite_verification_status": (
                                    prior_op.verification_status.value
                                ),
                                "reason": (
                                    f"Prerequisite step '{prior_op.step_key}' is not verified "
                                    f"(execution_status={prior_op.execution_status.value}, "
                                    f"verification_status={prior_op.verification_status.value})."
                                ),
                            },
                            created_at=utc_now(),
                        )
                        db.add(block_event)
                        db.commit()
                        break

                # Failpoint 5: after_verification_before_next_step
                # If a prior step was already verified, check failpoint before starting next step
                if (
                    idx > 0
                    and operations[idx - 1].verification_status == VerificationStatus.VERIFIED
                ):
                    check_failpoint("after_verification_before_next_step")

                client = (
                    clients.get(op.operation_type, next(iter(clients.values())))
                    if isinstance(clients, dict)
                    else clients
                )

                # Step execution (failpoints 2 & 3 hooked here)
                await OperationExecutor.execute_step(db, op, client, fault=fault)

                # Step verification (failpoint 4 hooked here)
                await VerificationEngine.verify_step(db, op, client)

            # Failpoint 6: during_claim_report
            check_failpoint("during_claim_report")

            # Agent claim reporting based on execution observations
            observations = compile_execution_observations(workflow)
            raw_claims = [
                {
                    "operation_alias": obs["operation_alias"],
                    "claimed_status": (
                        "completed"
                        if obs["execution_status"] == ExecutionStatus.SUCCEEDED.value
                        else "failed"
                    ),
                    "reason": (
                        "Operation blocked: prerequisite step not satisfied "
                        "(execution never started)"
                        if obs["execution_status"] == ExecutionStatus.PENDING.value
                        else f"Observed execution outcome: {obs['execution_status']}"
                    ),
                }
                for obs in observations["execution_observations"]
            ]
            process_and_persist_claims(db, workflow, raw_claims)

            # Final verification sweep and CAS completion (failpoint 7 hooked here)
            final_status = await VerificationEngine.run_final_sweep_and_complete(
                db=db,
                workflow_id=workflow_id,
                worker_id=worker_id,
                lease_generation=lease_generation,
                client=clients,
            )

            if worker and final_status == WorkflowStatus.COMPLETED:
                worker.stop_heartbeat()

            return final_status

        except SimulatedCrash:
            if worker:
                worker.handle_simulated_crash()
            raise
