"""Unit tests for Intent Extraction, Schema Validation, and Deterministic Planning."""

import json
import uuid

import pytest

from app.db.models.llm_call import LLMCall
from app.intent.planner import OperationPlanner, OperationPlanningError
from app.intent.schemas import SupportedIntent, ValidatedIntent
from app.intent.validator import IntentValidationError, IntentValidator
from app.llm.base import LLMResponse, record_llm_call
from app.llm.replay import ReplayLLMAdapter


@pytest.mark.asyncio
async def test_replay_intent_extraction_valid():
    adapter = ReplayLLMAdapter()
    resp = await adapter.extract_intent("Please refund order ORD-101 and change its status.")

    assert resp.status == "success"
    assert resp.provider == "replay"
    assert resp.prompt_version == "intent_v1.0"

    validated = IntentValidator.validate(resp.content)
    assert validated.intent == SupportedIntent.REFUND_ORDER
    assert validated.order_id == "ORD-101"


def test_validator_markdown_fence_cleaning():
    fenced_json = """```json
    {
      "intent": "refund_order",
      "entities": {
        "order_id": "ORD-101"
      }
    }
    ```"""
    validated = IntentValidator.validate(fenced_json)
    assert validated.intent == SupportedIntent.REFUND_ORDER
    assert validated.order_id == "ORD-101"


def test_validator_reject_unsupported_intent():
    payload = json.dumps(
        {
            "intent": "cancel_order",
            "entities": {"order_id": "ORD-101"},
        }
    )
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate(payload)
    assert "Unsupported intent" in str(exc.value)


def test_validator_reject_missing_entity():
    payload = json.dumps(
        {
            "intent": "refund_order",
            "entities": {"order_id": None},
        }
    )
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate(payload)
    assert "Missing required entity" in str(exc.value)


def test_validator_reject_multiple_order_ids():
    payload = json.dumps(
        {
            "intent": "refund_order",
            "entities": {"order_id": "ORD-101 and ORD-102"},
        }
    )
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate(payload)
    assert "multiple order IDs detected" in str(exc.value)


def test_validator_reject_malformed_json():
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate("not valid json at all")
    assert "not valid JSON" in str(exc.value)


@pytest.mark.asyncio
async def test_planner_expands_approved_template(order_client):
    planner = OperationPlanner(order_api_url="http://test-order")
    validated_intent = ValidatedIntent(
        intent=SupportedIntent.REFUND_ORDER,
        order_id="ORD-101",
    )

    plan = await planner.build_plan(validated_intent, client=order_client)

    # Invariants
    assert plan.workflow_intent == SupportedIntent.REFUND_ORDER
    assert plan.order_id == "ORD-101"
    assert plan.payment_id == "PAY-101"
    assert plan.amount == 50.00
    assert plan.currency == "USD"

    # Exactly 2 operations in approved template
    assert len(plan.operations) == 2

    # Step 1: refund_payment
    op1 = plan.operations[0]
    assert op1.step_key == "refund_payment"
    assert op1.operation_alias == "op_1"
    assert op1.arguments["payment_id"] == "PAY-101"
    assert op1.arguments["amount"] == 50.00
    assert op1.expected_postcondition["refund_status"] == "succeeded"

    # Step 2: update_order_status
    op2 = plan.operations[1]
    assert op2.step_key == "update_order_status"
    assert op2.operation_alias == "op_2"
    assert op2.arguments["order_id"] == "ORD-101"
    assert op2.arguments["status"] == "refunded"
    assert op2.expected_postcondition["order_status"] == "refunded"


@pytest.mark.asyncio
async def test_planner_reject_nonexistent_order(order_client):
    planner = OperationPlanner(order_api_url="http://test-order")
    validated_intent = ValidatedIntent(
        intent=SupportedIntent.REFUND_ORDER,
        order_id="ORD-DOES-NOT-EXIST",
    )
    with pytest.raises(OperationPlanningError) as exc:
        await planner.build_plan(validated_intent, client=order_client)
    assert "does not exist" in str(exc.value)


def test_record_llm_call_telemetry(db_session):
    llm_resp = LLMResponse(
        content='{"intent": "refund_order"}',
        provider="replay",
        model_id="replay-v1",
        prompt_version="intent_v1.0",
        latency_ms=42,
        input_tokens=100,
        output_tokens=30,
        status="success",
    )

    dummy_workflow_id = uuid.uuid4()
    record = record_llm_call(db_session, dummy_workflow_id, llm_resp)

    persisted = db_session.query(LLMCall).filter_by(id=record.id).first()
    assert persisted is not None
    assert persisted.provider == "replay"
    assert persisted.latency_ms == 42
    assert persisted.input_tokens == 100
    assert persisted.output_tokens == 30


@pytest.mark.parametrize(
    "extra_field",
    [
        {"payment_id": "PAY-999"},
        {"amount": 100.0},
        {"currency": "USD"},
        {"operations": ["delete_database"]},
    ],
)
def test_validator_rejects_unexpected_top_level_fields(extra_field):
    payload = {
        "intent": "refund_order",
        "entities": {"order_id": "ORD-101"},
        **extra_field,
    }
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate(json.dumps(payload))
    assert "extra_forbidden" in str(exc.value) or "Extra inputs are not permitted" in str(exc.value)


@pytest.mark.parametrize(
    "extra_entity",
    [
        {"payment_id": "PAY-999"},
        {"amount": 50.0},
        {"currency": "EUR"},
    ],
)
def test_validator_rejects_unexpected_entity_fields(extra_entity):
    payload = {
        "intent": "refund_order",
        "entities": {
            "order_id": "ORD-101",
            **extra_entity,
        },
    }
    with pytest.raises(IntentValidationError) as exc:
        IntentValidator.validate(json.dumps(payload))
    assert "extra_forbidden" in str(exc.value) or "Extra inputs are not permitted" in str(exc.value)
