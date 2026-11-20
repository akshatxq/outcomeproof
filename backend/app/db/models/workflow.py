"""Workflow entity definition."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import BigInteger, DateTime, Enum, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base, TimestampMixin
from app.db.models.enums import WorkflowStatus

if TYPE_CHECKING:
    from app.db.models.audit import AuditEvent
    from app.db.models.claim import AgentClaim
    from app.db.models.llm_call import LLMCall
    from app.db.models.operation import Operation


class Workflow(Base, TimestampMixin):
    """Represents a top-level business task workflow."""

    __tablename__ = "workflows"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    user_task: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    intent: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    workflow_status: Mapped[WorkflowStatus] = mapped_column(
        Enum(WorkflowStatus, native_enum=False, length=32),
        default=WorkflowStatus.QUEUED,
        nullable=False,
        index=True,
    )
    model_id: Mapped[str] = mapped_column(
        String(64),
        default="replay",
        nullable=False,
    )
    prompt_version: Mapped[str] = mapped_column(
        String(32),
        default="v1",
        nullable=False,
    )
    raw_intent_output: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    validated_plan: Mapped[Optional[dict]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=True,
    )
    failure_reason: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )

    # Worker leases & fencing columns (M3+)
    lease_owner: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    lease_generation: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False,
    )
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    operations: Mapped[List["Operation"]] = relationship(
        "Operation",
        back_populates="workflow",
        cascade="all, delete-orphan",
        order_by="Operation.created_at",
    )
    claims: Mapped[List["AgentClaim"]] = relationship(
        "AgentClaim",
        back_populates="workflow",
        cascade="all, delete-orphan",
    )
    llm_calls: Mapped[List["LLMCall"]] = relationship(
        "LLMCall",
        back_populates="workflow",
        cascade="all, delete-orphan",
    )
    audit_events: Mapped[List["AuditEvent"]] = relationship(
        "AuditEvent",
        back_populates="workflow",
        cascade="all, delete-orphan",
        order_by="AuditEvent.id",
    )

    __table_args__ = (Index("ix_workflows_queue", "workflow_status", "lease_expires_at"),)
