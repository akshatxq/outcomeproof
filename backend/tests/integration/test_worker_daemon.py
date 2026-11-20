"""Integration tests for Worker Daemon continuous polling, signals, and error handling."""

import os
import subprocess
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.errors import SimulatedCrash
from app.db.base import Base
from app.db.models.enums import WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow
from app.mock_services.order.models import order_store
from app.mock_services.payment.models import payment_store
from app.recovery.failpoints import failpoint
from app.workers.daemon import WorkerDaemon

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


def setup_queued_workflow(db) -> Workflow:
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
        idempotency_key=f"idem_daemon_{uuid.uuid4().hex[:8]}",
        external_reference=f"ref_daemon_{uuid.uuid4().hex[:8]}",
    )
    op2 = Operation(
        workflow_id=wf.id,
        step_key="update_order_status",
        operation_type="update_order_status",
        operation_alias="op_2",
        arguments={"order_id": "ORD-101", "status": "refunded"},
        expected_postcondition={"order_status": "refunded", "order_id": "ORD-101"},
        idempotency_key=f"idem_daemon_{uuid.uuid4().hex[:8]}",
        external_reference=f"ref_daemon_{uuid.uuid4().hex[:8]}",
    )
    db.add_all([op1, op2])
    db.commit()
    return wf


@pytest.mark.asyncio
async def test_daemon_polling_and_execution(pg_session_factory, payment_client, order_client):
    """Test 1: Daemon polls queued job and runs to COMPLETED."""
    with pg_session_factory() as db:
        wf = setup_queued_workflow(db)
        wf_id = wf.id

    daemon = WorkerDaemon(
        session_factory=pg_session_factory,
        worker_id="test-daemon-1",
        poll_interval_seconds=0.1,
    )

    processed = await daemon.run_once(payment_client=payment_client, order_client=order_client)
    assert processed is True

    with pg_session_factory() as db:
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        assert wf_db.workflow_status == WorkflowStatus.COMPLETED


@pytest.mark.asyncio
async def test_daemon_idle_polling(pg_session_factory):
    """Test 2: Idle poll returns False without throwing when queue is empty."""
    daemon = WorkerDaemon(
        session_factory=pg_session_factory,
        worker_id="test-daemon-idle",
        poll_interval_seconds=0.1,
    )
    processed = await daemon.run_once()
    assert processed is False


@pytest.mark.asyncio
async def test_daemon_graceful_shutdown(pg_session_factory):
    """Test 3: Shutdown request halts polling loop cleanly."""
    daemon = WorkerDaemon(
        session_factory=pg_session_factory,
        worker_id="test-daemon-shutdown",
        poll_interval_seconds=0.05,
    )

    daemon.request_shutdown(signum=15)
    assert daemon._stop_requested is True

    # run_loop should immediately exit
    await daemon.run_loop(max_iterations=5)
    assert daemon.is_running is False


@pytest.mark.asyncio
async def test_daemon_preserves_simulated_crash(pg_session_factory, payment_client, order_client):
    """Test 4: Invariant: SimulatedCrash is re-raised and leaves lease intact in DB."""
    with pg_session_factory() as db:
        wf = setup_queued_workflow(db)
        wf_id = wf.id

    daemon = WorkerDaemon(
        session_factory=pg_session_factory,
        worker_id="test-daemon-crash",
        poll_interval_seconds=0.1,
    )

    with failpoint("after_response_received"), pytest.raises(SimulatedCrash):
        await daemon.run_once(payment_client=payment_client, order_client=order_client)

    # Invariant: Status remains RUNNING, lease unreleased
    with pg_session_factory() as db:
        wf_db = db.query(Workflow).filter_by(id=wf_id).first()
        assert wf_db.workflow_status == WorkflowStatus.RUNNING
        assert wf_db.lease_owner == "test-daemon-crash"


def test_safe_pid_cleanup_in_subprocess():
    """Test 5: Verify cleanup safely terminates child processes without killing parent."""
    test_script = """
set -euo pipefail
CHILD_PIDS=()
cleanup() {
    trap - SIGINT SIGTERM EXIT
    for pid in "${CHILD_PIDS[@]:-}"; do
        if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
            kill -TERM "${pid}" 2>/dev/null || true
            wait "${pid}" 2>/dev/null || true
        fi
    done
}
trap cleanup SIGINT SIGTERM EXIT
sleep 10 &
CHILD_PIDS+=($!)
sleep 10 &
CHILD_PIDS+=($!)
echo "PIDS:${CHILD_PIDS[0]},${CHILD_PIDS[1]}"
exit 0
"""
    proc = subprocess.Popen(["bash", "-c", test_script], stdout=subprocess.PIPE, text=True)
    out, _ = proc.communicate(timeout=5.0)
    assert proc.returncode == 0

    pids_line = [line for line in out.splitlines() if line.startswith("PIDS:")][0]
    p1, p2 = [int(p) for p in pids_line.split(":")[1].split(",")]

    # Parent remains alive; child PIDs are terminated
    for pid in (p1, p2):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
