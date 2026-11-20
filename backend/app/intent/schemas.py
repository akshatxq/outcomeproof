"""Intent schemas and validated plan definitions."""

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class SupportedIntent(str, Enum):
    """Allowlist of supported intents for OutcomeProof MVP."""

    REFUND_ORDER = "refund_order"


class RawEntities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: Optional[str] = Field(None, description="Explicit order ID supplied by user")


class RawIntentOutput(BaseModel):
    """Raw structured output schema enforced on LLM generation."""

    model_config = ConfigDict(extra="forbid")
    intent: str = Field(..., description="Identified user intent")
    entities: RawEntities = Field(default_factory=RawEntities)


class ValidatedIntent(BaseModel):
    """Strictly validated intent with required entities."""

    intent: SupportedIntent
    order_id: str


class OperationTemplate(BaseModel):
    """Definition of an approved side-effect operation in the backend-owned plan."""

    step_key: str
    operation_type: str
    spec_version: str = "1.0"
    operation_alias: str
    arguments: Dict[str, Any]
    expected_postcondition: Dict[str, Any]


class OperationPlan(BaseModel):
    """Immutable, backend-constructed operation plan."""

    workflow_intent: SupportedIntent
    order_id: str
    payment_id: str
    amount: float
    currency: str
    operations: List[OperationTemplate]
