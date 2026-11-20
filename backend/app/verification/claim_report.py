"""Reporting agent generating structured claims strictly from execution observations."""

import uuid
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.db.base import utc_now
from app.db.models.claim import AgentClaim
from app.db.models.workflow import Workflow
from app.verification.claim_checker import evaluate_claim


def compile_execution_observations(workflow: Workflow) -> Dict[str, Any]:
    """Compiles execution-only observations without any verification or evidence data.

    Invariant: The report model must NEVER receive verifier results, verifier status,
    or final workflow status.
    """
    observations = []
    for op in workflow.operations:
        attempts_summary = [
            {
                "attempt_no": att.attempt_no,
                "http_status": att.response_status,
                "outcome": att.outcome,
            }
            for att in op.attempts
        ]
        observations.append(
            {
                "operation_alias": op.operation_alias,
                "operation_type": op.operation_type,
                "execution_status": op.execution_status.value,
                "attempts": attempts_summary,
            }
        )
    return {"execution_observations": observations}


def process_and_persist_claims(
    db: Session,
    workflow: Workflow,
    raw_claims_payload: List[Dict[str, Any]],
) -> List[AgentClaim]:
    """Evaluates agent claims against durable verification evidence and persists results."""
    # Ensure idempotency across crash recovery retries: clear prior claims for this workflow
    db.query(AgentClaim).filter_by(workflow_id=workflow.id).delete()

    known_aliases = {op.operation_alias: op for op in workflow.operations}
    persisted_claims = []

    for item in raw_claims_payload:
        alias = item.get("operation_alias")
        claimed_status = item.get("claimed_status")
        reason = item.get("reason")

        is_known = alias in known_aliases
        op = known_aliases.get(alias)
        verification_status = op.verification_status if op else None

        checker_result = evaluate_claim(
            claimed_status=claimed_status,
            verification_status=verification_status,
            is_alias_known=is_known,
        )

        claim_record = AgentClaim(
            id=uuid.uuid4(),
            workflow_id=workflow.id,
            operation_alias=str(alias or "unknown"),
            claimed_status=str(claimed_status or "unknown"),
            reason_for_display=reason,
            checker_result=checker_result,
            evaluated_at=utc_now(),
        )
        db.add(claim_record)
        persisted_claims.append(claim_record)

    db.commit()
    return persisted_claims
