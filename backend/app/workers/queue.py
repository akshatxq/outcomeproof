"""PostgreSQL-backed atomic job claiming and lease management."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import OutcomeProofError
from app.db.base import utc_now
from app.db.models.audit import AuditEvent
from app.db.models.enums import WorkflowStatus
from app.db.models.workflow import Workflow


class LeaseLostError(OutcomeProofError):
    """Raised when a worker detects its lease was lost or expired."""

    def __init__(self, message: str = "Worker lease was lost or expired."):
        super().__init__(message=message, code="LEASE_LOST")


@dataclass(frozen=True)
class ClaimedJob:
    """Represents an atomically acquired job lease."""

    workflow_id: UUID
    lease_owner: str
    lease_generation: int
    lease_expires_at: datetime


def claim_next_job(
    db: Session,
    worker_id: str,
    lease_duration_seconds: int = 10,
    now: Optional[datetime] = None,
) -> Optional[ClaimedJob]:
    """Atomically claim the next queued or expired running workflow using SKIP LOCKED.

    Invariant: Claim selection and lease update occur within a single short transaction.
    """
    current_time = now or utc_now()

    # 1. Select eligible workflow with row lock (skipping locked rows)
    # Eligible if QUEUED or (RUNNING and lease_expires_at < current_time)
    stmt = (
        select(Workflow)
        .where(
            (Workflow.workflow_status == WorkflowStatus.QUEUED)
            | (
                (Workflow.workflow_status == WorkflowStatus.RUNNING)
                & (Workflow.lease_expires_at < current_time)
            )
        )
        .order_by(Workflow.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )

    workflow = db.execute(stmt).scalars().first()
    if not workflow:
        return None

    new_generation = workflow.lease_generation + 1
    new_expires_at = current_time + timedelta(seconds=lease_duration_seconds)

    workflow.workflow_status = WorkflowStatus.RUNNING
    workflow.lease_owner = worker_id
    workflow.lease_generation = new_generation
    workflow.lease_expires_at = new_expires_at
    workflow.heartbeat_at = current_time
    workflow.updated_at = current_time

    # Append audit event in same transaction while row lock is held
    event = AuditEvent(
        workflow_id=workflow.id,
        event_type="workflow_claimed",
        details={
            "worker_id": worker_id,
            "lease_generation": new_generation,
        },
        created_at=current_time,
    )
    db.add(event)

    db.commit()

    return ClaimedJob(
        workflow_id=workflow.id,
        lease_owner=worker_id,
        lease_generation=new_generation,
        lease_expires_at=new_expires_at,
    )


def renew_heartbeat(
    db: Session,
    workflow_id: UUID,
    worker_id: str,
    lease_generation: int,
    lease_duration_seconds: int = 10,
    now: Optional[datetime] = None,
) -> datetime:
    """Extend lease expiration if worker ID, generation, status and validity window all match.

    Invariants:
    - Fails if workflow ID, worker ID, generation or RUNNING status do not match.
    - Fails if lease has already expired (cannot revive an expired lease).
    """
    current_time = now or utc_now()
    new_expires_at = current_time + timedelta(seconds=lease_duration_seconds)

    stmt = (
        update(Workflow)
        .where(
            Workflow.id == workflow_id,
            Workflow.lease_owner == worker_id,
            Workflow.lease_generation == lease_generation,
            Workflow.workflow_status == WorkflowStatus.RUNNING,
            Workflow.lease_expires_at >= current_time,
        )
        .values(
            lease_expires_at=new_expires_at,
            heartbeat_at=current_time,
            updated_at=current_time,
        )
    )

    result = db.execute(stmt)
    if result.rowcount == 0:
        db.rollback()
        raise LeaseLostError(
            f"Heartbeat renewal failed: lease for workflow {workflow_id} "
            f"was lost, expired, or claimed by a newer generation."
        )

    db.commit()
    return new_expires_at
