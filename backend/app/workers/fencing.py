"""Optimistic compare-and-swap (CAS) state transitions with lease generation fencing."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.errors import OutcomeProofError
from app.db.base import utc_now
from app.db.models.audit import AuditEvent
from app.db.models.enums import WorkflowStatus
from app.db.models.workflow import Workflow


class FencingError(OutcomeProofError):
    """Raised when a compare-and-swap state transition is rejected due to a stale lease."""

    def __init__(self, message: str = "State transition rejected by lease fencing."):
        super().__init__(message=message, code="FENCING_VIOLATION")


def transition_workflow_status(
    db: Session,
    workflow_id: UUID,
    worker_id: str,
    lease_generation: int,
    expected_status: WorkflowStatus,
    new_status: WorkflowStatus,
    failure_reason: Optional[str] = None,
    now: Optional[datetime] = None,
) -> None:
    """Execute optimistic compare-and-swap state transition fenced by lease_generation.

    Invariants:
    - Asserts workflow_id, lease_owner, lease_generation, and expected current status.
    - Stale worker writes update 0 rows and raise FencingError.
    - Stale workers can never overwrite a newer worker's state.
    """
    current_time = now or utc_now()

    values_to_update = {
        "workflow_status": new_status,
        "updated_at": current_time,
    }
    if failure_reason is not None:
        values_to_update["failure_reason"] = failure_reason

    stmt = (
        update(Workflow)
        .where(
            Workflow.id == workflow_id,
            Workflow.lease_owner == worker_id,
            Workflow.lease_generation == lease_generation,
            Workflow.workflow_status == expected_status,
        )
        .values(**values_to_update)
    )

    result = db.execute(stmt)
    if result.rowcount == 0:
        db.rollback()
        raise FencingError(
            f"Fencing violation: unable to transition workflow {workflow_id} "
            f"from {expected_status.value} to {new_status.value}. "
            f"Worker {worker_id} with generation {lease_generation} is stale or superseded."
        )

    # Append audit event in same transaction while row lock is held
    event = AuditEvent(
        workflow_id=workflow_id,
        event_type="workflow_status_changed",
        details={
            "from_status": expected_status.value,
            "to_status": new_status.value,
            "worker_id": worker_id,
            "lease_generation": lease_generation,
            "failure_reason": failure_reason,
        },
        created_at=current_time,
    )
    db.add(event)
    db.commit()
