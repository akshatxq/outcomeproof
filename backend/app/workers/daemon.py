"""Worker daemon process for continuous queue polling and execution."""

import asyncio
import contextlib
import logging
import os
import signal
from typing import Optional

import httpx
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.errors import SimulatedCrash
from app.db.models.enums import WorkflowStatus
from app.db.session import get_session_factory
from app.recovery.runner import WorkflowRunner
from app.workers.fencing import transition_workflow_status
from app.workers.worker import Worker

logger = logging.getLogger("outcomeproof.worker")
logging.basicConfig(
    level=settings.LOG_LEVEL,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
)


class WorkerDaemon:
    """Continuously polls PostgreSQL queue, executes workflows, and handles OS signals."""

    def __init__(
        self,
        session_factory: Optional[sessionmaker] = None,
        poll_interval_seconds: float = 1.0,
        worker_id: Optional[str] = None,
        lease_duration_seconds: int = 15,
        heartbeat_interval_seconds: int = 3,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.poll_interval_seconds = poll_interval_seconds
        self.worker = Worker(
            session_factory=self.session_factory,
            worker_id=worker_id,
            lease_duration_seconds=lease_duration_seconds,
            heartbeat_interval_seconds=heartbeat_interval_seconds,
        )
        self.is_running = False
        self._stop_requested = False

    def request_shutdown(self, signum=None, frame=None):
        logger.info(f"Shutdown requested (signal {signum}). Draining active workflow...")
        self._stop_requested = True
        self.is_running = False

    async def run_once(
        self,
        payment_client: Optional[httpx.AsyncClient] = None,
        order_client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        """Polls and executes at most one job. Returns True if a job was processed."""
        job = self.worker.claim_job()
        if not job:
            return False

        logger.info(
            f"Worker {self.worker.worker_id} acquired lease for workflow {job.workflow_id} "
            f"(gen {job.lease_generation})"
        )
        self.worker.start_heartbeat(job)

        try:
            p_client = payment_client or httpx.AsyncClient(timeout=10.0)
            o_client = order_client or httpx.AsyncClient(timeout=10.0)
            try:
                clients = {
                    "refund_payment": p_client,
                    "update_order_status": o_client,
                }
                with self.session_factory() as db:
                    final_status = await WorkflowRunner.run_workflow(
                        db=db,
                        workflow_id=job.workflow_id,
                        worker_id=job.lease_owner,
                        lease_generation=job.lease_generation,
                        clients=clients,
                        worker=self.worker,
                    )
                logger.info(
                    f"Workflow {job.workflow_id} concluded with status {final_status.value}"
                )
            finally:
                if not payment_client:
                    await p_client.aclose()
                if not order_client:
                    await o_client.aclose()

        except SimulatedCrash:
            logger.critical(f"Worker {self.worker.worker_id} crashed via SimulatedCrash.")
            self.worker.handle_simulated_crash()
            raise
        except Exception as e:
            logger.error(f"Error processing workflow {job.workflow_id}: {str(e)}", exc_info=True)
            self.worker.stop_heartbeat()
            try:
                with self.session_factory() as db:
                    transition_workflow_status(
                        db=db,
                        workflow_id=job.workflow_id,
                        worker_id=job.lease_owner,
                        lease_generation=job.lease_generation,
                        expected_status=WorkflowStatus.RUNNING,
                        new_status=WorkflowStatus.NEEDS_ATTENTION,
                        failure_reason=f"WORKER_ERROR: {str(e)[:60]}",
                    )
            except Exception as fence_err:
                logger.warning(
                    f"Could not transition failed workflow {job.workflow_id}: {fence_err}"
                )
        return True

    async def run_loop(
        self,
        max_iterations: Optional[int] = None,
        payment_client: Optional[httpx.AsyncClient] = None,
        order_client: Optional[httpx.AsyncClient] = None,
    ):
        """Main polling loop with graceful shutdown and idle sleep."""
        self.is_running = True
        iterations = 0

        try:
            while self.is_running and not self._stop_requested:
                if max_iterations is not None and iterations >= max_iterations:
                    break

                try:
                    processed = await self.run_once(
                        payment_client=payment_client, order_client=order_client
                    )
                    iterations += 1
                    if not processed and not self._stop_requested:
                        await asyncio.sleep(self.poll_interval_seconds)
                except SimulatedCrash:
                    raise
                except Exception as e:
                    logger.error(f"Unexpected queue poll error: {e}", exc_info=True)
                    if not self._stop_requested:
                        await asyncio.sleep(self.poll_interval_seconds)
        finally:
            self.is_running = False
            logger.info(f"Worker {self.worker.worker_id} loop stopped cleanly.")


def main():
    poll_interval = float(os.getenv("WORKER_POLL_INTERVAL", "1.0"))
    lease_duration = int(os.getenv("WORKER_LEASE_DURATION", "15"))
    heartbeat_interval = int(os.getenv("WORKER_HEARTBEAT_INTERVAL", "3"))

    daemon = WorkerDaemon(
        poll_interval_seconds=poll_interval,
        lease_duration_seconds=lease_duration,
        heartbeat_interval_seconds=heartbeat_interval,
    )

    def _sig_handler(sig, frame):
        daemon.request_shutdown(sig, frame)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    logger.info(f"Starting OutcomeProof Worker Daemon: {daemon.worker.worker_id}")
    with contextlib.suppress(KeyboardInterrupt, SystemExit):
        asyncio.run(daemon.run_loop())


if __name__ == "__main__":
    main()
