"""Milestone 5 Crash Recovery and Fault-Injection Tests."""

import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.errors import SimulatedCrash
from app.db.base import Base, utc_now
from app.db.models.enums import VerificationStatus, WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.mock_services.order.models import order_store
from app.mock_services.payment.models import payment_store
from app.recovery.failpoints import clear_failpoints, failpoint
from app.recovery.runner import WorkflowRunner
from app.workers.fencing import FencingError, transition_workflow_status
from app.workers.queue import claim_next_job
from app.workers.worker import Worker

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
    clear_failpoints()
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()
    payment_store.reset()
    order_store.reset()
    yield
    clear_failpoints()
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()


def setup_standard_workflow(db) -> Workflow:
    """Creates a standard 2-step refund workflow in QUEUED state."""
    wf = Workflow(
        user_task="Refund ORD-101",
        workflow_status=WorkflowStatus.QUEUED,
        lease_owner=None,
        lease_generation=0,
    )
    db.add(wf)
    db.commit()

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
        idempotency_key=f"idem_crash_{uuid.uuid4().hex[:8]}",
        external_reference=f"ref_crash_{uuid.uuid4().hex[:8]}",
    )
    op2 = Operation(
        workflow_id=wf.id,
        step_key="update_order_status",
        operation_type="update_order_status",
        operation_alias="op_2",
        arguments={"order_id": "ORD-101", "status": "refunded"},
        expected_postcondition={"order_status": "refunded", "order_id": "ORD-101"},
        idempotency_key=f"idem_crash_{uuid.uuid4().hex[:8]}",
        external_reference=f"ref_crash_{uuid.uuid4().hex[:8]}",
    )
    db.add_all([op1, op2])
    db.commit()
    return wf


@pytest.mark.asyncio
async def test_crash_1_after_intent_persisted(pg_session_factory, payment_client, order_client):
    """Crash 1: Worker crashes immediately after intent is persisted before any side-effect."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-1", lease_duration_seconds=5)
    job1 = worker1.claim_job()
    assert job1 is not None
    assert job1.lease_generation == 1

    # Execute under failpoint
    with (
        failpoint("after_intent_persisted"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Worker 1 stopped heartbeats, lease intact in DB
    assert worker1._heartbeat_thread is None
    with pg_session_factory() as db:
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        assert wf_db.workflow_status == WorkflowStatus.RUNNING
        assert wf_db.lease_owner == "worker-crash-1"

    # Deterministic reclaim by Worker 2 after lease expiry
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-2", lease_duration_seconds=10)
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        assert job2 is not None
        assert job2.workflow_id == wf_id
        assert job2.lease_generation == 2

    # Worker 2 runs workflow to completion
    with pg_session_factory() as db:
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

    # Oracle invariant check: exactly 1 refund committed
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1


@pytest.mark.asyncio
async def test_crash_2_after_external_refund_commits_before_response(
    pg_session_factory, payment_client, order_client
):
    """Crash 2: Mock API commits refund, but worker crashes before response is received."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-2", lease_duration_seconds=5)
    job1 = worker1.claim_job()
    assert job1 is not None

    with (
        failpoint("after_api_side_effect"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Side effect was committed in payment store
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1

    # Worker 2 reclaims and recovers safely using stable idempotency
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-2", lease_duration_seconds=10)
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        assert job2 is not None
        assert job2.lease_generation == 2

        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

    # Invariant: No duplicate refund created across recovery
    oracle_resp2 = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp2.json()) == 1


@pytest.mark.asyncio
async def test_crash_3_after_response_received_before_persistence(
    pg_session_factory, payment_client, order_client
):
    """Crash 3: Worker receives API response but crashes before persisting attempt/status."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-3", lease_duration_seconds=5)
    job1 = worker1.claim_job()

    with (
        failpoint("after_response_received"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Worker 2 recovers
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-3")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

    # Oracle check: strictly 1 refund
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1


@pytest.mark.asyncio
async def test_crash_4_before_verification_persisted(
    pg_session_factory, payment_client, order_client
):
    """Crash 4: Readback completes but crashes before persisting verification evidence."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-4", lease_duration_seconds=5)
    job1 = worker1.claim_job()

    with (
        failpoint("before_verification_persisted"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Worker 2 recovers
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-4")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1


@pytest.mark.asyncio
async def test_crash_5_after_verification_before_next_step(
    pg_session_factory, payment_client, order_client
):
    """Crash 5: Step 1 verified, crashes before Step 2 starts. Never re-executes step 1."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-5", lease_duration_seconds=5)
    job1 = worker1.claim_job()

    with (
        failpoint("after_verification_before_next_step"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Confirm step 1 is verified in DB
    with pg_session_factory() as db:
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        op1 = [op for op in wf_db.operations if op.step_key == "refund_payment"][0]
        assert op1.verification_status == VerificationStatus.VERIFIED

    # Worker 2 recovers
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-5")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

    # Oracle confirms step 1 was not re-executed
    oracle_resp = await payment_client.get("/oracle/payments/PAY-101/refunds")
    assert len(oracle_resp.json()) == 1


@pytest.mark.asyncio
async def test_crash_6_during_claim_report(pg_session_factory, payment_client, order_client):
    """Crash 6: Crashes during reporting; recovers cleanly without duplicating claims."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-6", lease_duration_seconds=5)
    job1 = worker1.claim_job()

    with (
        failpoint("during_claim_report"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Worker 2 recovers
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-6")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED

        # Claims are persisted and consistent
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        assert len(wf_db.claims) == 2


@pytest.mark.asyncio
async def test_crash_7_before_final_status_computation(
    pg_session_factory, payment_client, order_client
):
    """Crash 7: Crashes immediately before CAS status transition; completes on recovery."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-crash-7", lease_duration_seconds=5)
    job1 = worker1.claim_job()

    with (
        failpoint("before_final_status_computation"),
        pytest.raises(SimulatedCrash),
        pg_session_factory() as db,
    ):
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=job1.lease_generation,
            clients=clients,
            worker=worker1,
        )

    # Workflow is still RUNNING
    with pg_session_factory() as db:
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        assert wf_db.workflow_status == WorkflowStatus.RUNNING

    # Worker 2 recovers and achieves COMPLETED
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovery-7")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        final_status = await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )
        assert final_status == WorkflowStatus.COMPLETED


@pytest.mark.asyncio
async def test_stale_worker_fencing_after_recovery(
    pg_session_factory, payment_client, order_client
):
    """Fencing test: Stale worker attempting CAS after reclaim is rejected via FencingError."""
    clients = {"refund_payment": payment_client, "update_order_status": order_client}

    with pg_session_factory() as db:
        wf = setup_standard_workflow(db)
        wf_id = wf.id

    worker1 = Worker(pg_session_factory, worker_id="worker-stale-1", lease_duration_seconds=5)
    job1 = worker1.claim_job()
    assert job1.lease_generation == 1

    # Worker 1 simulated crash
    worker1.handle_simulated_crash()

    # Worker 2 reclaims and increments lease_generation to 2
    expired_time = utc_now() + timedelta(seconds=10)
    worker2 = Worker(pg_session_factory, worker_id="worker-recovered-2")
    with pg_session_factory() as db:
        job2 = claim_next_job(db, worker_id=worker2.worker_id, now=expired_time)
        assert job2.lease_generation == 2
        await WorkflowRunner.run_workflow(
            db=db,
            workflow_id=wf_id,
            worker_id=worker2.worker_id,
            lease_generation=job2.lease_generation,
            clients=clients,
            worker=worker2,
        )

    # Worker 1 wakes up and attempts CAS transition with generation 1
    with pytest.raises(FencingError) as exc_info, pg_session_factory() as db:
        transition_workflow_status(
            db=db,
            workflow_id=wf_id,
            worker_id=worker1.worker_id,
            lease_generation=1,
            expected_status=WorkflowStatus.RUNNING,
            new_status=WorkflowStatus.COMPLETED,
        )

    assert "stale or superseded" in str(exc_info.value)

    # Final DB check: workflow remains COMPLETED by worker2
    with pg_session_factory() as db:
        wf_final = db.query(Workflow).filter_by(id=wf_id).first()
        assert wf_final.workflow_status == WorkflowStatus.COMPLETED
        assert wf_final.lease_owner == "worker-recovered-2"
        assert wf_final.lease_generation == 2
