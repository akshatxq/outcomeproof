"""Worker process runner with background heartbeat renewal."""

import threading
import time
import uuid
from typing import Optional

from sqlalchemy.orm import sessionmaker

from app.db.models.enums import WorkflowStatus
from app.workers.fencing import transition_workflow_status
from app.workers.queue import ClaimedJob, LeaseLostError, claim_next_job, renew_heartbeat


class Worker:
    """PostgreSQL queue worker executing lease acquisition, heartbeats, and fencing."""

    def __init__(
        self,
        session_factory: sessionmaker,
        worker_id: Optional[str] = None,
        lease_duration_seconds: int = 10,
        heartbeat_interval_seconds: int = 3,
    ):
        self.session_factory = session_factory
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.lease_duration_seconds = lease_duration_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self._running = False
        self._current_job: Optional[ClaimedJob] = None
        self._lease_lost = False
        self._heartbeat_thread: Optional[threading.Thread] = None

    @property
    def is_lease_lost(self) -> bool:
        return self._lease_lost

    def claim_job(self) -> Optional[ClaimedJob]:
        """Poll and atomically acquire next job."""
        with self.session_factory() as db:
            job = claim_next_job(
                db=db,
                worker_id=self.worker_id,
                lease_duration_seconds=self.lease_duration_seconds,
            )
            if job:
                self._current_job = job
                self._lease_lost = False
            return job

    def start_heartbeat(self, job: ClaimedJob) -> None:
        """Start background heartbeat thread for an acquired lease."""
        self._current_job = job
        self._lease_lost = False
        self._running = True

        def _heartbeat_loop():
            while self._running and not self._lease_lost:
                time.sleep(self.heartbeat_interval_seconds)
                if not self._running:
                    break
                try:
                    with self.session_factory() as db:
                        renew_heartbeat(
                            db=db,
                            workflow_id=job.workflow_id,
                            worker_id=job.lease_owner,
                            lease_generation=job.lease_generation,
                            lease_duration_seconds=self.lease_duration_seconds,
                        )
                except LeaseLostError:
                    self._lease_lost = True
                    break
                except Exception:
                    # Transient database disconnect will retry on next interval
                    pass

        self._heartbeat_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
        self._heartbeat_thread.start()

    def stop_heartbeat(self) -> None:
        """Stop background heartbeat thread."""
        self._running = False
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=1.0)
        self._heartbeat_thread = None

    def handle_simulated_crash(self) -> None:
        """Simulates worker sudden death: stops heartbeat thread immediately
        without touching PostgreSQL (no lease release, no status change in DB)."""
        self._running = False
        self._heartbeat_thread = None
        self._current_job = None

    def complete_job(
        self, job: ClaimedJob, new_status: WorkflowStatus = WorkflowStatus.COMPLETED
    ) -> None:
        """Transition workflow to completed state via CAS."""
        self.stop_heartbeat()
        with self.session_factory() as db:
            transition_workflow_status(
                db=db,
                workflow_id=job.workflow_id,
                worker_id=job.lease_owner,
                lease_generation=job.lease_generation,
                expected_status=WorkflowStatus.RUNNING,
                new_status=new_status,
            )
        self._current_job = None
