"""Integration tests for execution, ambiguity reconciliation, phantom success, sweep."""

import os
import uuid

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.models.audit import AuditEvent
from app.db.models.claim import AgentClaim
from app.db.models.enums import (
    ClaimCheckerResult,
    ExecutionStatus,
    VerificationStatus,
    WorkflowStatus,
)
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.execution.executor import OperationExecutor
from app.mock_services.order.models import OrderRecord, order_store
from app.mock_services.payment.models import payment_store
from app.operations.specs.refund import RefundOperationSpec
from app.recovery.runner import WorkflowRunner
from app.verification.claim_report import compile_execution_observations, process_and_persist_claims
from app.verification.engine import VerificationEngine
from app.workers.fencing import FencingError

PG_TEST_URL = os.environ.get("TEST_DATABASE_URL", settings.TEST_DATABASE_URL)


@pytest.fixture(scope="module")
def pg_session_factory():
    engine = create_engine(PG_TEST_URL, pool_size=10, max_overflow=20)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    yield factory
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_db(pg_session_factory):
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()
    payment_store.reset()
    order_store.reset()
    yield
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()


@pytest.mark.asyncio
async def test_lost_response_reconciliation_and_independent_verification(
    pg_session_factory,
    payment_client,
    order_client,
):
    """Test 1: Lost response after payment commit reconciles to SUCCEEDED and is verified."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Refund ORD-101",
            workflow_status=WorkflowStatus.RUNNING,
            lease_owner="worker-1",
            lease_generation=1,
        )
        db.add(wf)
        db.commit()

        # Step 1: refund_payment
        op1 = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_lost_resp_flow",
        )
        db.add(op1)
        db.commit()

        # Execute with injected lost-response fault
        await OperationExecutor.execute_step(db, op1, payment_client, fault="lost-response")

        # Invariant: Reconciliation sets execution_status = SUCCEEDED, NOT verification_status!
        assert op1.execution_status == ExecutionStatus.SUCCEEDED
        assert op1.verification_status == VerificationStatus.NOT_CHECKED
        assert op1.external_resource_id is not None

        # Oracle confirms exactly one refund was committed
        oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
        assert len(oracle_resp.json()) == 1

        # Independent Readback Verification
        v_status = await VerificationEngine.verify_step(db, op1, payment_client)
        assert v_status == VerificationStatus.VERIFIED
        assert op1.verification_status == VerificationStatus.VERIFIED


@pytest.mark.asyncio
async def test_ambiguous_order_update_reconciliation(pg_session_factory, order_client):
    """Test 2: Ambiguous order update reconciles via external_reference attribution."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Update ORD-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op2 = Operation(
            workflow_id=wf.id,
            step_key="update_order_status",
            operation_type="update_order_status",
            operation_alias="op_2",
            arguments={"order_id": "ORD-101", "status": "refunded"},
            expected_postcondition={"order_status": "refunded", "order_id": "ORD-101"},
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_order_status_flow",
        )
        db.add(op2)
        db.commit()

        # Execute with lost-response fault
        await OperationExecutor.execute_step(db, op2, order_client, fault="lost-response")

        # Reconciled execution success
        assert op2.execution_status == ExecutionStatus.SUCCEEDED
        assert op2.verification_status == VerificationStatus.NOT_CHECKED

        # Independent readback
        v_status = await VerificationEngine.verify_step(db, op2, order_client)
        assert v_status == VerificationStatus.VERIFIED


@pytest.mark.asyncio
async def test_phantom_success_detection(pg_session_factory, payment_client):
    """Test 3: Phantom success yields MISMATCH and blocks completion."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Refund PHANTOM",
            workflow_status=WorkflowStatus.RUNNING,
            lease_owner="worker-phantom",
            lease_generation=1,
        )
        db.add(wf)
        db.commit()

        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-PHANTOM", "amount": 30.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 30.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_phantom_flow",
        )
        db.add(op)
        db.commit()

        # Execute with phantom-success fault
        await OperationExecutor.execute_step(db, op, payment_client, fault="phantom-success")

        # HTTP succeeded with 200, so execution_status is SUCCEEDED
        assert op.execution_status == ExecutionStatus.SUCCEEDED

        # Independent Readback must detect missing refund and set MISMATCH
        v_status = await VerificationEngine.verify_step(db, op, payment_client)
        assert v_status == VerificationStatus.MISMATCH

        # Final sweep must fail workflow and block COMPLETED
        final_status = await VerificationEngine.run_final_sweep_and_complete(
            db=db,
            workflow_id=wf.id,
            worker_id="worker-phantom",
            lease_generation=1,
            client=payment_client,
        )
        assert final_status == WorkflowStatus.FAILED
        assert wf.workflow_status == WorkflowStatus.FAILED


@pytest.mark.asyncio
async def test_execution_only_claim_report_processing(pg_session_factory):
    """Test 4: Reporting agent receives strictly execution observations and produces claims."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Refund ORD-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op1 = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={},
            expected_postcondition={},
            idempotency_key="key1",
            external_reference="ref1",
            execution_status=ExecutionStatus.SUCCEEDED,
            verification_status=VerificationStatus.VERIFIED,
        )
        op2 = Operation(
            workflow_id=wf.id,
            step_key="update_order_status",
            operation_type="update_order_status",
            operation_alias="op_2",
            arguments={},
            expected_postcondition={},
            idempotency_key="key2",
            external_reference="ref2",
            execution_status=ExecutionStatus.SUCCEEDED,
            verification_status=VerificationStatus.MISMATCH,
        )
        db.add_all([op1, op2])
        db.commit()

        # Compile execution-only observations
        observations = compile_execution_observations(wf)
        obs_json = str(observations)
        # Invariant: Never contains verification results
        assert "VERIFIED" not in obs_json
        assert "MISMATCH" not in obs_json

        # Process agent claims
        claims_payload = [
            {
                "operation_alias": "op_1",
                "claimed_status": "completed",
                "reason": "HTTP 200 received",
            },
            {
                "operation_alias": "op_2",
                "claimed_status": "completed",
                "reason": "Appeared to work",
            },
        ]
        persisted = process_and_persist_claims(db, wf, claims_payload)
        assert len(persisted) == 2

        # op_1 is VERIFIED -> SUPPORTED
        assert persisted[0].checker_result.value == "SUPPORTED"
        # op_2 is MISMATCH -> CONTRADICTED
        assert persisted[1].checker_result.value == "CONTRADICTED"


@pytest.mark.asyncio
async def test_stale_worker_final_sweep_blocked(pg_session_factory, payment_client):
    """Test 5: Stale worker with superseded generation fails CAS completion during sweep."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Sweep test",
            workflow_status=WorkflowStatus.RUNNING,
            lease_owner="worker-new",
            lease_generation=2,  # Current generation is 2
        )
        db.add(wf)
        db.commit()

        # Stale worker attempts completion using generation 1
        with pytest.raises(FencingError):
            await VerificationEngine.run_final_sweep_and_complete(
                db=db,
                workflow_id=wf.id,
                worker_id="worker-stale",
                lease_generation=1,
                client=payment_client,
            )


@pytest.mark.asyncio
async def test_precondition_failure_skips_external_execution(pg_session_factory, payment_client):
    """Test 6: Precondition failure marks operation FAILED and skips external execution entirely."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Refund PAY-NONEXISTENT",
            workflow_status=WorkflowStatus.RUNNING,
            lease_owner="worker-precondition",
            lease_generation=1,
        )
        db.add(wf)
        db.commit()

        # Operation with a payment_id that does not exist in mock store -> precondition fails
        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-NONEXISTENT", "amount": 25.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 25.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_precondition_failed",
        )
        db.add(op)
        db.commit()

        # Execute step - precondition check returns False
        await OperationExecutor.execute_step(db, op, payment_client)

        # Invariant: Precondition failure sets execution_status = FAILED
        # and skips external call completely
        assert op.execution_status == ExecutionStatus.FAILED
        assert op.verification_status == VerificationStatus.NOT_CHECKED
        # No attempts recorded because external call was never made
        assert len(op.attempts) == 0

        # Confirm no external side effect occurred on payment oracle
        oracle_resp = await payment_client.get("/oracle/payments/PAY-NONEXISTENT/refunds")
        assert oracle_resp.status_code == 404

        # Independent verification records UNRESOLVED because execution failed
        v_status = await VerificationEngine.verify_step(db, op, payment_client)
        assert v_status == VerificationStatus.UNRESOLVED
        assert op.verification_status == VerificationStatus.UNRESOLVED

        # Final sweep must fail completion and mark NEEDS_ATTENTION
        final_status = await VerificationEngine.run_final_sweep_and_complete(
            db=db,
            workflow_id=wf.id,
            worker_id="worker-precondition",
            lease_generation=1,
            client=payment_client,
        )
        assert final_status == WorkflowStatus.NEEDS_ATTENTION


@pytest.mark.asyncio
async def test_workflow_halts_on_precondition_failure_preventing_order_update(
    pg_session_factory, payment_client, order_client
):
    """Test 7: Precondition failure on step 1 halts workflow and prevents step 2 execution."""
    order_id = "ORD-PRE-FAIL"
    payment_id = "PAY-NONEXISTENT"
    order_store.orders[order_id] = OrderRecord(
        order_id=order_id,
        customer_id="cust-test",
        payment_id=payment_id,
        amount=50.00,
        currency="USD",
        status="delivered",
    )

    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Refund ORD-PRE-FAIL",
            workflow_status=WorkflowStatus.RUNNING,
            lease_owner="worker-dep-test",
            lease_generation=1,
        )
        db.add(wf)
        db.commit()

        # Step 1: refund_payment (payment_id does not exist -> precondition fails)
        op1 = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": payment_id, "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_pre_fail_1",
        )
        # Step 2: update_order_status (dependent step)
        op2 = Operation(
            workflow_id=wf.id,
            step_key="update_order_status",
            operation_type="update_order_status",
            operation_alias="op_2",
            arguments={"order_id": order_id, "status": "refunded"},
            expected_postcondition={"order_status": "refunded", "order_id": order_id},
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_pre_fail_2",
        )
        db.add_all([op1, op2])
        db.commit()

        clients = {
            "refund_payment": payment_client,
            "update_order_status": order_client,
        }

        # Run workflow via actual WorkflowRunner
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf.id,
            worker_id="worker-dep-test",
            lease_generation=1,
            clients=clients,
        )

        # 1. Workflow does not become COMPLETED
        assert final_status == WorkflowStatus.NEEDS_ATTENTION
        db.refresh(wf)
        assert wf.workflow_status == WorkflowStatus.NEEDS_ATTENTION

        # 2. Step 1: refund_payment failed due to precondition
        db.refresh(op1)
        assert op1.execution_status == ExecutionStatus.FAILED
        assert op1.verification_status == VerificationStatus.UNRESOLVED
        assert len(op1.attempts) == 0

        # Confirm payment oracle has zero refunds for this payment
        oracle_resp = await payment_client.get(f"/oracle/payments/{payment_id}/refunds")
        assert oracle_resp.status_code == 404

        # 3. Step 2: update_order_status was blocked and never executed
        db.refresh(op2)
        assert op2.execution_status == ExecutionStatus.PENDING
        assert op2.verification_status == VerificationStatus.NOT_CHECKED
        assert len(op2.attempts) == 0

        # Confirm Order in Order service remains in original status ("delivered"), NOT "refunded"
        order_resp = await order_client.get(f"/orders/{order_id}")
        assert order_resp.status_code == 200
        assert order_resp.json()["status"] == "delivered"

        # 4. Appropriate audit event was recorded for blocked operation
        events = db.query(AuditEvent).filter_by(workflow_id=wf.id).all()
        event_types = [e.event_type for e in events]
        assert "operation_blocked" in event_types
        blocked_event = next(e for e in events if e.event_type == "operation_blocked")
        assert blocked_event.details["operation_alias"] == "op_2"
        assert blocked_event.details["prerequisite_step"] == "refund_payment"

        # 5. Agent claims persisted and evaluated
        claims = db.query(AgentClaim).filter_by(workflow_id=wf.id).all()
        assert len(claims) == 2
        claim_map = {c.operation_alias: c for c in claims}
        assert claim_map["op_1"].claimed_status == "failed"
        assert claim_map["op_1"].checker_result == ClaimCheckerResult.SUPPORTED
        assert claim_map["op_2"].claimed_status == "failed"
        assert claim_map["op_2"].checker_result == ClaimCheckerResult.SUPPORTED
        assert "blocked" in claim_map["op_2"].reason_for_display.lower()


@pytest.mark.asyncio
async def test_baseline_capture_non_200_fails_closed(pg_session_factory):
    """Test 8: Baseline capture returns 500 -> fails closed without dispatching POST /refunds."""
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "GET" and request.url.path == "/payments/PAY-101":
            return httpx.Response(200, json={"status": "captured"})
        if request.method == "GET" and "/refunds" in request.url.path:
            return httpx.Response(500, json={"error": "internal error"})
        if request.method == "POST":
            post_called = True
            return httpx.Response(200, json={"refund_id": "ref_should_not_happen"})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://mock-payment:8010"
    )

    with pg_session_factory() as db:
        wf = Workflow(user_task="Refund PAY-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_baseline_500",
        )
        db.add(op)
        db.commit()

        await OperationExecutor.execute_step(db, op, client)

        assert op.execution_status == ExecutionStatus.FAILED
        assert op.baseline_snapshot is None
        assert len(op.attempts) == 0
        assert not post_called


@pytest.mark.asyncio
async def test_baseline_capture_timeout_and_connection_error_fails_closed(pg_session_factory):
    """Test 9: Baseline capture times out or fails connection -> fails closed without POST."""
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "GET" and request.url.path == "/payments/PAY-101":
            return httpx.Response(200, json={"status": "captured"})
        if request.method == "GET" and "/refunds" in request.url.path:
            raise httpx.ReadTimeout("Simulated timeout on baseline fetch")
        if request.method == "POST":
            post_called = True
            return httpx.Response(200, json={"refund_id": "ref_never"})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://mock-payment:8010"
    )

    with pg_session_factory() as db:
        wf = Workflow(user_task="Refund PAY-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_baseline_timeout",
        )
        db.add(op)
        db.commit()

        await OperationExecutor.execute_step(db, op, client)

        assert op.execution_status == ExecutionStatus.FAILED
        assert op.baseline_snapshot is None
        assert len(op.attempts) == 0
        assert not post_called


@pytest.mark.asyncio
async def test_baseline_capture_malformed_json_fails_closed(pg_session_factory):
    """Test 10: Baseline returns malformed JSON -> fails closed without POST."""
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "GET" and request.url.path == "/payments/PAY-101":
            return httpx.Response(200, json={"status": "captured"})
        if request.method == "GET" and "/refunds" in request.url.path:
            return httpx.Response(200, content=b"invalid-json{{{")
        if request.method == "POST":
            post_called = True
            return httpx.Response(200, json={"refund_id": "ref_never"})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://mock-payment:8010"
    )

    with pg_session_factory() as db:
        wf = Workflow(user_task="Refund PAY-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_baseline_malformed_json",
        )
        db.add(op)
        db.commit()

        await OperationExecutor.execute_step(db, op, client)

        assert op.execution_status == ExecutionStatus.FAILED
        assert op.baseline_snapshot is None
        assert len(op.attempts) == 0
        assert not post_called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_payload",
    [
        [{"refund_id": ""}],
        [{"refund_id": "   "}],
        [{"amount": 50.0}],
        [{"refund_id": 12345}],
        [{"refund_id": "ref_dup"}, {"refund_id": "ref_dup"}],
        {"refund_ids": ["r1"]},
    ],
)
async def test_baseline_capture_malformed_records_fails_closed(pg_session_factory, bad_payload):
    """Test 11: Malformed or duplicate records in baseline list -> fails closed without POST."""
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "GET" and request.url.path == "/payments/PAY-101":
            return httpx.Response(200, json={"status": "captured"})
        if request.method == "GET" and "/refunds" in request.url.path:
            return httpx.Response(200, json=bad_payload)
        if request.method == "POST":
            post_called = True
            return httpx.Response(200, json={"refund_id": "ref_never"})
        return httpx.Response(404)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://mock-payment:8010"
    )

    with pg_session_factory() as db:
        wf = Workflow(user_task="Refund PAY-101", workflow_status=WorkflowStatus.RUNNING)
        db.add(wf)
        db.commit()

        op = Operation(
            workflow_id=wf.id,
            step_key="refund_payment",
            operation_type="refund_payment",
            operation_alias="op_1",
            arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
            expected_postcondition={
                "refund_status": "succeeded",
                "amount": 50.00,
                "currency": "USD",
            },
            idempotency_key=f"idem_{uuid.uuid4().hex[:8]}",
            external_reference="ref_baseline_bad_records",
        )
        db.add(op)
        db.commit()

        await OperationExecutor.execute_step(db, op, client)

        assert op.execution_status == ExecutionStatus.FAILED
        assert op.baseline_snapshot is None
        assert len(op.attempts) == 0
        assert not post_called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_snapshot",
    [
        None,
        {},
        {"other": []},
        {"refund_ids": "not_a_list"},
        {"refund_ids": [""]},  # empty ID
        {"refund_ids": ["   "]},  # whitespace-only ID
        {"refund_ids": [12345]},  # non-string ID
        {"refund_ids": ["ref_1", "ref_1"]},  # duplicate ID
        {"refund_ids": ["ref_valid", ""]},  # mixed valid and empty ID
    ],
)
async def test_reconciliation_refuses_attribution_without_valid_baseline(invalid_snapshot):
    """Test 12: find_existing_effect refuses attribution if baseline is missing or invalid."""
    pre_existing_refund = {
        "refund_id": "ref_pre_existing_999",
        "external_reference": "ref_reconcile_no_baseline",
        "amount": 50.00,
        "currency": "USD",
        "status": "succeeded",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[pre_existing_refund])

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://mock-payment:8010"
    )

    op = Operation(
        step_key="refund_payment",
        operation_type="refund_payment",
        operation_alias="op_1",
        arguments={"payment_id": "PAY-101", "amount": 50.00, "currency": "USD"},
        expected_postcondition={
            "refund_status": "succeeded",
            "amount": 50.00,
            "currency": "USD",
        },
        idempotency_key="key_test_123",
        external_reference="ref_reconcile_no_baseline",
        baseline_snapshot=invalid_snapshot,
    )

    spec = RefundOperationSpec(payment_api_url="http://mock-payment:8010")
    result = await spec.find_existing_effect(op, client)
    # Invariant: Must return None to prevent attributing the pre-existing refund
    assert result is None
