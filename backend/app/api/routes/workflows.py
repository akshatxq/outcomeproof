"""Workflow management REST routes."""

import hashlib
import uuid
from typing import Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import (
    AttemptSummary,
    AuditEventSummary,
    ClaimSummary,
    OperationDetail,
    VerificationSummary,
    WorkflowCreateRequest,
    WorkflowDetailResponse,
    WorkflowListResponse,
    WorkflowSummaryResponse,
)
from app.core.config import settings
from app.db.base import utc_now
from app.db.models.audit import AuditEvent
from app.db.models.client_idempotency import ClientIdempotency
from app.db.models.enums import ExecutionStatus, VerificationStatus, WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.db.session import get_db
from app.intent.planner import OperationPlanner
from app.intent.validator import IntentValidator
from app.llm.gemini import GeminiLLMAdapter
from app.llm.replay import ReplayLLMAdapter

router = APIRouter(prefix="/workflows", tags=["Workflows"])


async def get_order_service_client():
    """Provides HTTP client for Order API preflight reads."""
    async with httpx.AsyncClient() as client:
        yield client


def _to_workflow_detail(wf: Workflow) -> WorkflowDetailResponse:
    """Helper converting Workflow ORM model to API response schema."""
    ops = []
    for op in wf.operations:
        attempts = [
            AttemptSummary(
                attempt_no=a.attempt_no,
                response_status=a.response_status,
                outcome=a.outcome,
                error_message=a.error_message,
                started_at=a.started_at,
                finished_at=a.finished_at,
            )
            for a in op.attempts
        ]
        verifications = [
            VerificationSummary(
                check_name=v.check_name,
                status=v.status,
                expected_state=v.expected_state,
                observed_state=v.observed_state,
                evidence_reference=v.evidence_reference,
                is_final_sweep=v.is_final_sweep,
                checked_at=v.checked_at,
            )
            for v in op.verification_results
        ]
        ops.append(
            OperationDetail(
                id=op.id,
                step_key=op.step_key,
                operation_type=op.operation_type,
                operation_alias=op.operation_alias,
                arguments=op.arguments,
                expected_postcondition=op.expected_postcondition,
                execution_status=op.execution_status,
                verification_status=op.verification_status,
                attempts=attempts,
                verification_results=verifications,
            )
        )

    claims = [
        ClaimSummary(
            id=c.id,
            operation_alias=c.operation_alias,
            claimed_status=c.claimed_status,
            checker_result=c.checker_result,
            reason_for_display=c.reason_for_display,
            evaluated_at=c.evaluated_at,
        )
        for c in wf.claims
    ]

    events = [
        AuditEventSummary(
            id=e.id,
            event_type=e.event_type,
            details=e.details,
            created_at=e.created_at,
        )
        for e in wf.audit_events
    ]

    return WorkflowDetailResponse(
        id=wf.id,
        user_task=wf.user_task,
        intent=wf.intent,
        workflow_status=wf.workflow_status,
        model_id=wf.model_id,
        prompt_version=wf.prompt_version,
        failure_reason=wf.failure_reason,
        lease_owner=wf.lease_owner,
        lease_generation=wf.lease_generation,
        created_at=wf.created_at,
        updated_at=wf.updated_at,
        operations=ops,
        claims=claims,
        audit_events=events,
    )


@router.post(
    "",
    response_model=WorkflowDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create and enqueue workflow",
)
async def create_workflow(
    payload: WorkflowCreateRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    order_client: httpx.AsyncClient = Depends(get_order_service_client),
):
    """Creates a new natural-language workflow with strict client idempotency.

    Invariants:
    - LLM extraction and deterministic planning run OUTSIDE database transactions.
    - Idempotency key uniqueness enforced by PostgreSQL constraint.
    - Matching request hash returns existing workflow.
    - Mismatched request hash returns HTTP 409 Conflict.
    """
    request_hash = hashlib.sha256(payload.prompt.strip().encode("utf-8")).hexdigest()

    # 1. Fast read: check existing idempotency record before planning
    existing_record = db.query(ClientIdempotency).filter_by(idempotency_key=idempotency_key).first()
    if existing_record:
        if existing_record.request_hash == request_hash:
            wf = db.query(Workflow).filter_by(id=existing_record.workflow_id).first()
            if wf:
                return _to_workflow_detail(wf)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key reused with different request payload.",
        )

    # 2. Planning phase OUTSIDE database transaction
    mode = (settings.DEFAULT_EXECUTION_MODE or "").strip().upper()
    if mode == "LIVE":
        if not settings.GEMINI_API_KEY or not settings.GEMINI_API_KEY.strip():
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Configuration error: DEFAULT_EXECUTION_MODE is set to 'LIVE' "
                    "but GEMINI_API_KEY is not configured."
                ),
            )
        adapter = GeminiLLMAdapter(
            api_key=settings.GEMINI_API_KEY,
            model_id=settings.GEMINI_MODEL_ID,
        )
    elif mode == "REPLAY":
        adapter = ReplayLLMAdapter()
    else:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Configuration error: Unsupported DEFAULT_EXECUTION_MODE "
                f"'{settings.DEFAULT_EXECUTION_MODE}'. Supported modes: 'LIVE', 'REPLAY'."
            ),
        )

    llm_resp = await adapter.extract_intent(payload.prompt)
    if llm_resp.status != "success":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Intent extraction failed: {llm_resp.error_message}",
        )

    try:
        validated_intent = IntentValidator.validate(llm_resp.content)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Intent validation error: {str(e)}",
        ) from e

    order_api_url = (
        str(order_client.base_url).rstrip("/")
        if str(order_client.base_url)
        and not str(order_client.base_url).startswith("http://testserver")
        else settings.MOCK_ORDER_URL
    )
    planner = OperationPlanner(order_api_url=order_api_url)
    try:
        plan = await planner.build_plan(validated_intent, order_client)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Planning error: {str(e)}",
        ) from e

    workflow_id = uuid.uuid4()
    now = utc_now()

    wf = Workflow(
        id=workflow_id,
        user_task=payload.prompt,
        intent=validated_intent.intent.value,
        workflow_status=WorkflowStatus.QUEUED,
        model_id=llm_resp.provider,
        prompt_version=llm_resp.prompt_version,
        raw_intent_output=llm_resp.content,
        validated_plan=plan.model_dump(),
        lease_owner=None,
        lease_generation=0,
        created_at=now,
        updated_at=now,
    )

    operations = []
    for tmpl in plan.operations:
        op = Operation(
            id=uuid.uuid4(),
            workflow_id=workflow_id,
            step_key=tmpl.step_key,
            operation_type=tmpl.operation_type,
            spec_version="1.0",
            operation_alias=tmpl.operation_alias,
            arguments=tmpl.arguments,
            expected_postcondition=tmpl.expected_postcondition,
            execution_status=ExecutionStatus.PENDING,
            verification_status=VerificationStatus.NOT_CHECKED,
            idempotency_key=f"idem_{uuid.uuid4().hex[:12]}",
            external_reference=f"ref_{uuid.uuid4().hex[:12]}",
            created_at=now,
            updated_at=now,
        )
        operations.append(op)

    audit_event = AuditEvent(
        workflow_id=workflow_id,
        event_type="workflow_created",
        details={
            "prompt": payload.prompt,
            "intent": validated_intent.intent.value,
            "order_id": validated_intent.order_id,
            "operations_count": len(operations),
        },
        created_at=now,
    )

    idemp = ClientIdempotency(
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        workflow_id=workflow_id,
        created_at=now,
    )

    # 3. Short atomic transaction persisting idempotency, workflow, operations, and audit event
    try:
        db.add(wf)
        db.add_all(operations)
        db.add(audit_event)
        db.add(idemp)
        db.commit()
    except IntegrityError as err:
        db.rollback()
        # Handle concurrent submission race condition
        existing = db.query(ClientIdempotency).filter_by(idempotency_key=idempotency_key).first()
        if existing and existing.request_hash == request_hash:
            existing_wf = db.query(Workflow).filter_by(id=existing.workflow_id).first()
            if existing_wf:
                return _to_workflow_detail(existing_wf)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key reused or concurrent submission conflict.",
        ) from err

    db.refresh(wf)
    return _to_workflow_detail(wf)


@router.get(
    "",
    response_model=WorkflowListResponse,
    summary="List workflows with pagination",
)
def list_workflows(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: Optional[WorkflowStatus] = Query(None, alias="status"),
    db: Session = Depends(get_db),
):
    """Retrieve paginated list of workflow summaries."""
    query = select(Workflow)
    if status_filter:
        query = query.where(Workflow.workflow_status == status_filter)

    query = query.order_by(Workflow.created_at.desc())

    total = db.query(Workflow).count()
    workflows = db.execute(query.offset(offset).limit(limit)).scalars().all()

    items = [
        WorkflowSummaryResponse(
            id=w.id,
            user_task=w.user_task,
            intent=w.intent,
            workflow_status=w.workflow_status,
            lease_owner=w.lease_owner,
            lease_generation=w.lease_generation,
            created_at=w.created_at,
            updated_at=w.updated_at,
        )
        for w in workflows
    ]

    return WorkflowListResponse(items=items, total=total)


@router.get(
    "/{workflow_id}",
    response_model=WorkflowDetailResponse,
    summary="Get complete workflow details",
)
def get_workflow(
    workflow_id: UUID,
    db: Session = Depends(get_db),
):
    """Retrieve complete aggregate workflow state."""
    wf = db.query(Workflow).filter_by(id=workflow_id).first()
    if not wf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )
    return _to_workflow_detail(wf)


@router.post(
    "/{workflow_id}/resume",
    response_model=WorkflowDetailResponse,
    summary="Safely resume an interrupted or stalled workflow",
)
def resume_workflow(
    workflow_id: UUID,
    db: Session = Depends(get_db),
):
    """Fenced and atomic workflow resumption.

    Rules:
    - COMPLETED / QUEUED: Rejected with HTTP 409 Conflict.
    - RUNNING: Rejected with HTTP 409 (active or expired RUNNING are handled by queue reclaim).
    - NEEDS_ATTENTION: Re-queues workflow via atomic CAS transition incrementing lease_generation.
    """
    wf = db.query(Workflow).filter_by(id=workflow_id).first()
    if not wf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )

    current_status = wf.workflow_status

    if current_status == WorkflowStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot resume a workflow that is already COMPLETED.",
        )

    if current_status == WorkflowStatus.QUEUED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workflow is already QUEUED for execution.",
        )

    if current_status == WorkflowStatus.RUNNING:
        now = utc_now()
        if wf.lease_expires_at and wf.lease_expires_at > now:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workflow is currently executing with an active worker lease.",
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workflow lease is expired and eligible for automatic worker queue reclaim.",
            )

    if current_status == WorkflowStatus.NEEDS_ATTENTION:
        now = utc_now()
        # Atomic compare-and-swap transition holding row lock
        stmt = (
            update(Workflow)
            .where(
                Workflow.id == workflow_id,
                Workflow.workflow_status == WorkflowStatus.NEEDS_ATTENTION,
            )
            .values(
                workflow_status=WorkflowStatus.QUEUED,
                lease_owner=None,
                lease_generation=Workflow.lease_generation + 1,
                updated_at=now,
            )
        )
        res = db.execute(stmt)
        if res.rowcount == 0:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Concurrent state transition conflict on resume.",
            )

        event = AuditEvent(
            workflow_id=workflow_id,
            event_type="workflow_resumed",
            details={
                "from_status": WorkflowStatus.NEEDS_ATTENTION.value,
                "to_status": WorkflowStatus.QUEUED.value,
            },
            created_at=now,
        )
        db.add(event)
        db.commit()
        db.refresh(wf)
        return _to_workflow_detail(wf)

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Workflow status '{current_status.value}' is not eligible for manual resume.",
    )
