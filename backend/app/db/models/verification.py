"""Verification results entity."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base, utc_now
from app.db.models.enums import VerificationStatus

if TYPE_CHECKING:
    from app.db.models.operation import Operation


class VerificationResult(Base):
    """Independent evidence recorded by readback verification checks."""

    __tablename__ = "verification_results"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    operation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("operations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_name: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus, native_enum=False, length=32),
        nullable=False,
    )
    expected_state: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
    )
    observed_state: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
    )
    evidence_reference: Mapped[str] = mapped_column(
        String(256),
        nullable=False,
    )
    is_final_sweep: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    operation: Mapped["Operation"] = relationship(
        "Operation",
        back_populates="verification_results",
    )
