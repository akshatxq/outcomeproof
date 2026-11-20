"""Server-Sent Events (SSE) streaming route for workflow updates."""

import asyncio
import json
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.db.models.audit import AuditEvent
from app.db.models.enums import WorkflowStatus
from app.db.models.workflow import Workflow
from app.db.session import get_db, get_session_factory

router = APIRouter(prefix="/workflows", tags=["Events"])


async def sse_event_stream(
    workflow_id: UUID,
    start_cursor: int,
    request: Request,
):
    """Asynchronous generator streaming audit events as Server-Sent Events (SSE).

    Invariants:
    - Replays events after `start_cursor` before live polling.
    - Dynamically advances cursor monotonically to avoid duplicate delivery and gaps.
    - Periodically yields keep-alive comments to prevent proxy timeouts.
    - Terminates cleanly upon client disconnect or workflow terminal state.
    """
    cursor = start_cursor
    is_terminal = False
    keepalive_ticks = 0
    session_factory = get_session_factory()

    while True:
        if await request.is_disconnected():
            break

        # Query batch of events strictly greater than current cursor
        with session_factory() as db:
            events = (
                db.query(AuditEvent)
                .filter(AuditEvent.workflow_id == workflow_id, AuditEvent.id > cursor)
                .order_by(AuditEvent.id.asc())
                .limit(50)
                .all()
            )
            wf = db.query(Workflow.workflow_status).filter_by(id=workflow_id).first()
            if wf and wf[0] in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED):
                is_terminal = True

        if events:
            for ev in events:
                cursor = ev.id
                payload = json.dumps(
                    {
                        "id": ev.id,
                        "workflow_id": str(ev.workflow_id),
                        "event_type": ev.event_type,
                        "details": ev.details,
                        "created_at": ev.created_at.isoformat(),
                    }
                )
                yield f"id: {ev.id}\nevent: {ev.event_type}\ndata: {payload}\n\n"
        else:
            if is_terminal:
                yield 'event: complete\ndata: {"status": "terminal"}\n\n'
                break

            keepalive_ticks += 1
            if keepalive_ticks >= 4:
                keepalive_ticks = 0
                yield ": keep-alive\n\n"

            await asyncio.sleep(0.3)


@router.get(
    "/{workflow_id}/events",
    summary="Subscribe to workflow event updates via Server-Sent Events (SSE)",
)
async def get_workflow_events(
    workflow_id: UUID,
    request: Request,
    last_event_id: Optional[str] = Header(None, alias="Last-Event-ID"),
    db: Session = Depends(get_db),
):
    """Subscribes to live and replayed workflow audit events."""
    wf = db.query(Workflow).filter_by(id=workflow_id).first()
    if not wf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )

    start_cursor = 0
    if last_event_id:
        try:
            start_cursor = int(last_event_id)
        except ValueError:
            start_cursor = 0

    return StreamingResponse(
        sse_event_stream(
            workflow_id=workflow_id,
            start_cursor=start_cursor,
            request=request,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
