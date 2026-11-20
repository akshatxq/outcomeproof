"""Operation ledger entity definition."""

import uuid
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Enum, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base, TimestampMixin
from app.db.models.enums import ExecutionStatus, VerificationStatus

if TYPE_CHECKING:
    from app.db.models.attempt import OperationAttempt
    from app.db.models.verification import VerificationResult
    from app.db.models.workflow import Workflow


class Operation(Base, TimestampMixin):
    """Durable record of a single logical step in an operation plan."""

    __tablename__ = "operations"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    operation_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    spec_version: Mapped[str] = mapped_column(
        String(16),
        default="1.0",
        nullable=False,
    )
    operation_alias: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    arguments: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        default=dict,
        nullable=False,
    )

    # Invariant: Execution status is strictly decoupled from verification status
    execution_status: Mapped[ExecutionStatus] = mapped_column(
        Enum(ExecutionStatus, native_enum=False, length=32),
        default=ExecutionStatus.PENDING,
        nullable=False,
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus, native_enum=False, length=32),
        default=VerificationStatus.NOT_CHECKED,
        nullable=False,
    )

    # Idempotency and reconciliation identities
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    external_reference: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    external_resource_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
    )
    baseline_snapshot: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    expected_postcondition: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        default=dict,
        nullable=False,
    )

    # Relationships
    workflow: Mapped["Workflow"] = relationship(
        "Workflow",
        back_populates="operations",
    )
    attempts: Mapped[List["OperationAttempt"]] = relationship(
        "OperationAttempt",
        back_populates="operation",
        cascade="all, delete-orphan",
        order_by="OperationAttempt.attempt_no",
    )
    verification_results: Mapped[List["VerificationResult"]] = relationship(
        "VerificationResult",
        back_populates="operation",
        cascade="all, delete-orphan",
        order_by="VerificationResult.checked_at",
    )

    __table_args__ = (
        UniqueConstraint("workflow_id", "step_key", name="uq_operations_workflow_step_key"),
    )
