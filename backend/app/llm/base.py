"""LLM Adapter protocols, metadata structures, and telemetry persistence."""

import uuid
from typing import Any, Optional, Protocol

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.models.llm_call import LLMCall


class LLMResponse(BaseModel):
    """Standardized response from any LLM provider adapter."""

    content: str
    raw_response: Any = None
    provider: str
    model_id: str
    prompt_version: str
    latency_ms: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    status: str = "success"  # "success", "rate_limited", "failed"
    error_message: Optional[str] = None


class LLMAdapter(Protocol):
    """Protocol implemented by live and replay model adapters."""

    async def extract_intent(self, user_task: str) -> LLMResponse:
        """Extract structured intent JSON from a user prompt."""
        ...


def record_llm_call(
    db: Session,
    workflow_id: Optional[uuid.UUID],
    response: LLMResponse,
    purpose: str = "intent_extraction",
) -> LLMCall:
    """Persist sanitized LLM invocation metadata into PostgreSQL llm_calls table.

    Invariant: Secrets, API keys, and sensitive auth data are never persisted.
    """
    call_record = LLMCall(
        id=uuid.uuid4(),
        workflow_id=workflow_id,
        provider=response.provider,
        model_id=response.model_id,
        purpose=purpose,
        prompt_version=response.prompt_version,
        latency_ms=response.latency_ms,
        status=response.status,
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
    )
    db.add(call_record)
    db.commit()
    db.refresh(call_record)
    return call_record
