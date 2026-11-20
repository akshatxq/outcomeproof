"""Agent claims entity."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now
from app.db.models.enums import ClaimCheckerResult

if TYPE_CHECKING:
    from app.db.models.workflow import Workflow


class AgentClaim(Base):
    """Claims emitted by reporting LLM based on execution observations only."""

    __tablename__ = "agent_claims"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    operation_alias: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    claimed_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    reason_for_display: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    checker_result: Mapped[ClaimCheckerResult] = mapped_column(
        Enum(ClaimCheckerResult, native_enum=False, length=32),
        default=ClaimCheckerResult.NOT_ASSESSED,
        nullable=False,
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    workflow: Mapped["Workflow"] = relationship(
        "Workflow",
        back_populates="claims",
    )
