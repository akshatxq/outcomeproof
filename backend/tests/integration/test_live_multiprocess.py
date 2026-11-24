"""Live multi-process backend validation for OutcomeProof.

Tests real separate OS processes:
1. Normal refund workflow -> COMPLETED with independent verification.
2. Lost response post-commit -> timeout reconciliation, exactly one refund.
3. Phantom HTTP 200 -> MISMATCH detected, never COMPLETED, zero refunds.
4. Partial failure -> enters NEEDS_ATTENTION, resume completes without duplicate refund.
5. Worker process crash -> real SIGKILL after side-effect, expired-lease recovery.
"""

import os
import random
import signal
import socket
import subprocess
import sys
import time
import uuid
from typing import Dict, List, Optional

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.base import Base
from app.db.models.enums import VerificationStatus, WorkflowStatus
from app.db.models.workflow import Workflow

PG_TEST_URL = os.environ.get("TEST_DATABASE_URL", settings.TEST_DATABASE_URL)


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(url: str, timeout: float = 10.0) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        try:
            with httpx.Client(timeout=1.0) as client:
                resp = client.get(f"{url}/health")
                if resp.status_code == 200:
                    return True
        except Exception:
            time.sleep(0.1)
    return False


class LiveStack:
    def __init__(
        self,
        payment_port: int,
        order_port: int,
        backend_port: int,
        procs: List[subprocess.Popen],
        session_factory: sessionmaker,
    ):
        self.payment_url = f"http://127.0.0.1:{payment_port}"
        self.order_url = f"http://127.0.0.1:{order_port}"
        self.backend_url = f"http://127.0.0.1:{backend_port}"
        self.procs = procs
        self.session_factory = session_factory
        self.worker_procs: List[subprocess.Popen] = []

    def reset_mocks(self):
        with httpx.Client(timeout=2.0) as client:
            client.post(f"{self.payment_url}/test-control/reset")
            client.post(f"{self.order_url}/test-control/reset")

    def seed_payment(self, payment_id: str, amount: float = 50.0, status: str = "captured"):
        with httpx.Client(timeout=2.0) as client:
            resp = client.post(
                f"{self.payment_url}/test-control/seed",
                json={
                    "payment_id": payment_id,
                    "amount": amount,
                    "currency": "USD",
                    "status": status,
                },
            )
            assert resp.status_code == 200

    def seed_order(
        self,
        order_id: str,
        payment_id: str,
        amount: float = 50.0,
        status: str = "delivered",
    ):
        with httpx.Client(timeout=2.0) as client:
            resp = client.post(
                f"{self.order_url}/test-control/seed",
                json={
                    "order_id": order_id,
                    "payment_id": payment_id,
                    "amount": amount,
                    "currency": "USD",
                    "status": status,
                },
            )
            assert resp.status_code == 200

    def set_payment_fault(self, fault_type: str, latency: float = 0.0):
        with httpx.Client(timeout=2.0) as client:
            resp = client.post(
                f"{self.payment_url}/test-control/fault",
                json={"fault_type": fault_type, "latency_seconds": latency},
            )
            assert resp.status_code == 200

    def set_order_fault(self, fault_type: str):
        with httpx.Client(timeout=2.0) as client:
            resp = client.post(
                f"{self.order_url}/test-control/fault",
                json={"fault_type": fault_type},
            )
            assert resp.status_code == 200

    def oracle_get_payment_refunds(self, payment_id: str) -> List[Dict]:
        """Test-only oracle readback directly from the mock payment internal ledger."""
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(f"{self.payment_url}/oracle/payments/{payment_id}/refunds")
            if resp.status_code == 404:
                return []
            assert resp.status_code == 200
            return resp.json()

    def create_workflow(self, prompt: str, idempotency_key: str) -> Dict:
        with httpx.Client(timeout=5.0) as client:
            resp = client.post(
                f"{self.backend_url}/api/workflows",
                json={"prompt": prompt},
                headers={"Idempotency-Key": idempotency_key},
            )
            assert resp.status_code in (200, 201)
            return resp.json()

    def get_workflow(self, workflow_id: str) -> Dict:
        with httpx.Client(timeout=5.0) as client:
            resp = client.get(f"{self.backend_url}/api/workflows/{workflow_id}")
            assert resp.status_code == 200
            return resp.json()

    def resume_workflow(self, workflow_id: str) -> Dict:
        with httpx.Client(timeout=5.0) as client:
            resp = client.post(f"{self.backend_url}/api/workflows/{workflow_id}/resume")
            assert resp.status_code in (200, 202)
            return resp.json()

    def spawn_worker(
        self,
        worker_id: Optional[str] = None,
        lease_duration: int = 3,
        poll_interval: float = 0.2,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> subprocess.Popen:
        env = os.environ.copy()
        env["DATABASE_URL"] = PG_TEST_URL
        env["MOCK_PAYMENT_URL"] = self.payment_url
        env["MOCK_ORDER_URL"] = self.order_url
        env["WORKER_LEASE_DURATION"] = str(lease_duration)
        env["WORKER_POLL_INTERVAL"] = str(poll_interval)
        if worker_id:
            env["WORKER_ID"] = worker_id
        if extra_env:
            env.update(extra_env)

        proc = subprocess.Popen(
            [sys.executable, "-m", "app.workers.daemon"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.worker_procs.append(proc)
        return proc

    def stop_workers(self):
        for proc in self.worker_procs:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        self.worker_procs.clear()

    def wait_for_terminal_status(self, workflow_id: str, timeout: float = 15.0) -> str:
        start = time.time()
        while time.time() - start < timeout:
            with self.session_factory() as db:
                wf = db.query(Workflow).filter_by(id=workflow_id).first()
                if wf and wf.workflow_status in (
                    WorkflowStatus.COMPLETED,
                    WorkflowStatus.FAILED,
                    WorkflowStatus.NEEDS_ATTENTION,
                ):
                    return wf.workflow_status.value
            time.sleep(0.2)
        with self.session_factory() as db:
            wf = db.query(Workflow).filter_by(id=workflow_id).first()
            return wf.workflow_status.value if wf else "NOT_FOUND"


@pytest.fixture(scope="module")
def live_stack():
    """Module-level live stack starting real Mock Payment, Mock Order, and Backend processes."""
    payment_port = _get_free_port()
    order_port = _get_free_port()
    backend_port = _get_free_port()

    engine = create_engine(PG_TEST_URL, pool_size=10, max_overflow=20)
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    env_base = os.environ.copy()
    env_base["ENVIRONMENT"] = "testing"
    env_base["DATABASE_URL"] = PG_TEST_URL
    env_base["MOCK_PAYMENT_URL"] = f"http://127.0.0.1:{payment_port}"
    env_base["MOCK_ORDER_URL"] = f"http://127.0.0.1:{order_port}"
    env_base["ENABLE_MOCK_TEST_ENDPOINTS"] = "true"
    env_base["DEFAULT_EXECUTION_MODE"] = "REPLAY"

    # 1. Start Mock Payment API
    p_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.mock_services.payment.app:payment_app",
            "--port",
            str(payment_port),
            "--log-level",
            "warning",
        ],
        env=env_base,
    )

    # 2. Start Mock Order API
    o_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.mock_services.order.app:order_app",
            "--port",
            str(order_port),
            "--log-level",
            "warning",
        ],
        env=env_base,
    )

    # 3. Start Backend API
    b_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(backend_port),
            "--log-level",
            "warning",
        ],
        env=env_base,
    )

    procs = [p_proc, o_proc, b_proc]

    # Verify readiness of all 3 HTTP services
    assert _wait_for_health(f"http://127.0.0.1:{payment_port}"), "Mock Payment failed to start"
    assert _wait_for_health(f"http://127.0.0.1:{order_port}"), "Mock Order failed to start"
    assert _wait_for_health(f"http://127.0.0.1:{backend_port}"), "Backend API failed to start"

    stack = LiveStack(
        payment_port=payment_port,
        order_port=order_port,
        backend_port=backend_port,
        procs=procs,
        session_factory=session_factory,
    )

    try:
        yield stack
    finally:
        stack.stop_workers()
        for proc in procs:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture(autouse=True)
def per_test_cleanup(live_stack):
    """Ensure mocks and faults are reset and workers drained before and after every test."""
    live_stack.reset_mocks()
    yield
    live_stack.stop_workers()
    live_stack.reset_mocks()


def test_live_normal_refund_workflow(live_stack: LiveStack):
    """Scenario 1: Full multi-process normal refund flow reaches COMPLETED after verification."""
    order_id = f"ORD-{random.randint(100000, 999999)}"
    payment_id = f"PAY-{random.randint(100000, 999999)}"
    idem_key = f"key-{uuid.uuid4().hex[:8]}"

    live_stack.seed_payment(payment_id, amount=50.0)
    live_stack.seed_order(order_id, payment_id, amount=50.0)

    # Launch live worker process
    live_stack.spawn_worker(lease_duration=5, poll_interval=0.2)

    # Submit task via REST API
    res = live_stack.create_workflow(f"Please refund order {order_id}", idem_key)
    workflow_id = res["id"]

    # Poll until terminal
    status = live_stack.wait_for_terminal_status(workflow_id, timeout=12.0)
    assert status == WorkflowStatus.COMPLETED.value

    # Direct PostgreSQL assertion
    with live_stack.session_factory() as db:
        wf = db.query(Workflow).filter_by(id=workflow_id).first()
        assert wf.workflow_status == WorkflowStatus.COMPLETED
        assert len(wf.operations) == 2
        for op in wf.operations:
            assert op.verification_status == VerificationStatus.VERIFIED

    # Independent oracle assertion: exactly 1 refund in payment store
    refunds = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(refunds) == 1
    assert refunds[0]["amount"] == 50.0


def test_live_lost_response_reconciliation(live_stack: LiveStack):
    """Scenario 2: Real network timeout post-commit reconciles with exactly one refund."""
    order_id = f"ORD-{random.randint(100000, 999999)}"
    payment_id = f"PAY-{random.randint(100000, 999999)}"
    idem_key = f"key-{uuid.uuid4().hex[:8]}"

    live_stack.seed_payment(payment_id, amount=75.0)
    live_stack.seed_order(order_id, payment_id, amount=75.0)

    # Inject lost-response on mock payment
    live_stack.set_payment_fault("lost-response", latency=5.2)

    live_stack.spawn_worker(lease_duration=8, poll_interval=0.2)

    res = live_stack.create_workflow(f"Please refund order {order_id}", idem_key)
    workflow_id = res["id"]

    status = live_stack.wait_for_terminal_status(workflow_id, timeout=15.0)
    assert status == WorkflowStatus.COMPLETED.value

    # Direct PostgreSQL assertion: reconciles timeout and completes
    with live_stack.session_factory() as db:
        wf = db.query(Workflow).filter_by(id=workflow_id).first()
        assert wf.workflow_status == WorkflowStatus.COMPLETED

    # Oracle assertion: exactly 1 refund committed (no duplicate on reconciliation)
    refunds = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(refunds) == 1
    assert refunds[0]["amount"] == 75.0


def test_live_phantom_http_200_fails_verification(live_stack: LiveStack):
    """Scenario 3: Phantom HTTP 200 produces MISMATCH and never reaches COMPLETED."""
    order_id = f"ORD-{random.randint(100000, 999999)}"
    payment_id = f"PAY-{random.randint(100000, 999999)}"
    idem_key = f"key-{uuid.uuid4().hex[:8]}"

    live_stack.seed_payment(payment_id, amount=40.0)
    live_stack.seed_order(order_id, payment_id, amount=40.0)

    # Inject phantom-success on mock payment
    live_stack.set_payment_fault("phantom-success")

    live_stack.spawn_worker(lease_duration=5, poll_interval=0.2)

    res = live_stack.create_workflow(f"Please refund order {order_id}", idem_key)
    workflow_id = res["id"]

    status = live_stack.wait_for_terminal_status(workflow_id, timeout=10.0)
    # Must never be COMPLETED
    assert status != WorkflowStatus.COMPLETED.value

    # PostgreSQL assertion: verification results record MISMATCH
    with live_stack.session_factory() as db:
        wf = db.query(Workflow).filter_by(id=workflow_id).first()
        assert wf.workflow_status != WorkflowStatus.COMPLETED
        # Check operations
        refund_op = next(
            (op for op in wf.operations if op.operation_type == "refund_payment"),
            None,
        )
        assert refund_op is not None
        assert refund_op.verification_status == VerificationStatus.MISMATCH

    # Oracle assertion: 0 refunds committed in reality
    refunds = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(refunds) == 0


def test_live_partial_failure_and_resume(live_stack: LiveStack):
    """Scenario 4: Order status 500 triggers NEEDS_ATTENTION; resume completes safely."""
    order_id = f"ORD-{random.randint(100000, 999999)}"
    payment_id = f"PAY-{random.randint(100000, 999999)}"
    idem_key = f"key-{uuid.uuid4().hex[:8]}"

    live_stack.seed_payment(payment_id, amount=60.0)
    live_stack.seed_order(order_id, payment_id, amount=60.0)

    # Incur order update failure
    live_stack.set_order_fault("internal-error")

    live_stack.spawn_worker(lease_duration=5, poll_interval=0.2)

    res = live_stack.create_workflow(f"Please refund order {order_id}", idem_key)
    workflow_id = res["id"]

    status = live_stack.wait_for_terminal_status(workflow_id, timeout=10.0)
    assert status == WorkflowStatus.NEEDS_ATTENTION.value

    # Oracle confirms payment refund succeeded once
    refunds_first = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(refunds_first) == 1

    # Clear fault and resume workflow
    live_stack.set_order_fault("none")
    live_stack.resume_workflow(workflow_id)

    status_resumed = live_stack.wait_for_terminal_status(workflow_id, timeout=10.0)
    assert status_resumed == WorkflowStatus.COMPLETED.value

    # Oracle asserts STILL exactly 1 refund (resume did NOT double-refund)
    refunds_final = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(refunds_final) == 1
    assert refunds_final[0]["amount"] == 60.0


def test_live_worker_sigkill_and_recovery(live_stack: LiveStack):
    """Scenario 5: Worker is SIGKILLed post-refund-commit; Worker 2 recovers safely."""
    order_id = f"ORD-{random.randint(100000, 999999)}"
    payment_id = f"PAY-{random.randint(100000, 999999)}"
    idem_key = f"key-{uuid.uuid4().hex[:8]}"

    live_stack.seed_payment(payment_id, amount=100.0)
    live_stack.seed_order(order_id, payment_id, amount=100.0)

    # Start Worker 1 configured to pause immediately after response received
    w1 = live_stack.spawn_worker(
        worker_id="worker_victim",
        lease_duration=3,
        poll_interval=0.2,
        extra_env={"OUTCOMEPROOF_PAUSE_FAILPOINT": "after_response_received"},
    )

    res = live_stack.create_workflow(f"Please refund order {order_id}", idem_key)
    workflow_id = res["id"]

    # Wait for Worker 1 to hit pause failpoint
    paused = False
    start_wait = time.time()
    while time.time() - start_wait < 10.0:
        line = w1.stdout.readline() if w1.stdout else ""
        if "[FAILPOINT:PAUSED:after_response_received]" in line:
            paused = True
            break
        time.sleep(0.05)

    assert paused, "Worker 1 did not reach after_response_received pause point"

    # Immediately terminate Worker 1 with real OS SIGKILL
    os.kill(w1.pid, signal.SIGKILL)
    w1.wait(timeout=2.0)
    assert w1.returncode in (-signal.SIGKILL, 137)

    # Verify Mock Payment API kept running and holds the committed refund
    oracle_refunds_mid = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(oracle_refunds_mid) == 1, "Payment refund was not committed in mock API"

    # PostgreSQL check: workflow is still RUNNING (lease held by dead worker_victim)
    with live_stack.session_factory() as db:
        wf = db.query(Workflow).filter_by(id=workflow_id).first()
        assert wf.workflow_status == WorkflowStatus.RUNNING

    # Wait for the 3-second lease to expire in PostgreSQL
    time.sleep(3.5)

    # Start Worker 2 (clean replacement worker)
    live_stack.spawn_worker(
        worker_id="worker_rescuer",
        lease_duration=5,
        poll_interval=0.2,
    )

    # Worker 2 should claim the expired lease, reconcile the refund, and finish
    status = live_stack.wait_for_terminal_status(workflow_id, timeout=12.0)
    assert status == WorkflowStatus.COMPLETED.value

    # Direct PostgreSQL assertion: verified and completed
    with live_stack.session_factory() as db:
        wf = db.query(Workflow).filter_by(id=workflow_id).first()
        assert wf.workflow_status == WorkflowStatus.COMPLETED
        for op in wf.operations:
            assert op.verification_status == VerificationStatus.VERIFIED

    # Final oracle assertion: STILL exactly 1 refund (reconciled, no duplicate)
    oracle_refunds_final = live_stack.oracle_get_payment_refunds(payment_id)
    assert len(oracle_refunds_final) == 1, f"Expected 1 refund, found {len(oracle_refunds_final)}!"
    assert oracle_refunds_final[0]["amount"] == 100.0
