"""Pydantic v2 schemas for User-Facing REST and SSE API."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.enums import (
    ClaimCheckerResult,
    ExecutionStatus,
    VerificationStatus,
    WorkflowStatus,
)


class WorkflowCreateRequest(BaseModel):
    """Request payload to create and enqueue a new natural-language workflow."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Natural language task prompt (e.g. 'Please refund order ORD-101')",
    )


class AttemptSummary(BaseModel):
    attempt_no: int
    response_status: Optional[int]
    outcome: str
    error_message: Optional[str]
    started_at: datetime
    finished_at: datetime


class VerificationSummary(BaseModel):
    check_name: str
    status: VerificationStatus
    expected_state: Dict[str, Any]
    observed_state: Dict[str, Any]
    evidence_reference: str
    is_final_sweep: bool
    checked_at: datetime


class OperationDetail(BaseModel):
    id: UUID
    step_key: str
    operation_type: str
    operation_alias: str
    arguments: Dict[str, Any]
    expected_postcondition: Dict[str, Any]
    execution_status: ExecutionStatus
    verification_status: VerificationStatus
    attempts: List[AttemptSummary] = []
    verification_results: List[VerificationSummary] = []


class ClaimSummary(BaseModel):
    id: UUID
    operation_alias: str
    claimed_status: str
    checker_result: ClaimCheckerResult
    reason_for_display: Optional[str]
    evaluated_at: datetime


class AuditEventSummary(BaseModel):
    id: int
    event_type: str
    details: Dict[str, Any]
    created_at: datetime


class WorkflowSummaryResponse(BaseModel):
    id: UUID
    user_task: str
    intent: Optional[str]
    workflow_status: WorkflowStatus
    lease_owner: Optional[str]
    lease_generation: int
    created_at: datetime
    updated_at: datetime


class WorkflowDetailResponse(BaseModel):
    id: UUID
    user_task: str
    intent: Optional[str]
    workflow_status: WorkflowStatus
    model_id: str
    prompt_version: str
    failure_reason: Optional[str]
    lease_owner: Optional[str]
    lease_generation: int
    created_at: datetime
    updated_at: datetime
    operations: List[OperationDetail] = []
    claims: List[ClaimSummary] = []
    audit_events: List[AuditEventSummary] = []


class WorkflowListResponse(BaseModel):
    items: List[WorkflowSummaryResponse]
    total: int


class ProblemDetail(BaseModel):
    """RFC 7807 compliant Problem Details error envelope."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: Optional[str] = None
