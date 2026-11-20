"""Integration tests for execution, ambiguity reconciliation, phantom success, sweep."""

import os
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.models.enums import ExecutionStatus, VerificationStatus, WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.execution.executor import OperationExecutor
from app.mock_services.order.models import order_store
from app.mock_services.payment.models import payment_store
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
