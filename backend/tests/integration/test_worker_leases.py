"""PostgreSQL concurrency, lease fencing, and crash recovery integration tests."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base, utc_now
from app.db.models.enums import WorkflowStatus
from app.db.models.workflow import Workflow
from app.workers.fencing import FencingError, transition_workflow_status
from app.workers.queue import LeaseLostError, claim_next_job, renew_heartbeat

PG_TEST_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://postgres@localhost:54321/outcomeproof_test",
)


@pytest.fixture(scope="module")
def pg_session_factory():
    """Provides a PostgreSQL engine and session factory for live concurrency tests."""
    engine = create_engine(
        PG_TEST_URL,
        pool_size=10,
        max_overflow=20,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    yield factory
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_workflows(pg_session_factory):
    """Clean workflows table before and after each test."""
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()
    yield
    with pg_session_factory() as db:
        db.query(Workflow).delete()
        db.commit()


def test_competing_workers_claim_distinct_jobs(pg_session_factory):
    """Test 1: Multiple parallel workers claim distinct queued jobs using SKIP LOCKED."""
    # Seed 5 queued workflows
    workflow_ids = []
    with pg_session_factory() as db:
        for i in range(5):
            wf = Workflow(
                user_task=f"Task {i}",
                workflow_status=WorkflowStatus.QUEUED,
                model_id="replay",
                prompt_version="v1",
            )
            db.add(wf)
            db.commit()
            workflow_ids.append(wf.id)

    def _worker_claim(worker_idx: int):
        with pg_session_factory() as db:
            return claim_next_job(db, worker_id=f"worker-{worker_idx}")

    # Launch 5 workers concurrently
    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(_worker_claim, range(5)))

    # Invariant: Each worker claimed a job; no duplicates
    claimed_jobs = [r for r in results if r is not None]
    assert len(claimed_jobs) == 5

    claimed_wf_ids = {j.workflow_id for j in claimed_jobs}
    assert claimed_wf_ids == set(workflow_ids)
    assert all(j.lease_generation == 1 for j in claimed_jobs)

    # 6th claim must return None (queue empty)
    with pg_session_factory() as db:
        assert claim_next_job(db, worker_id="worker-extra") is None


def test_heartbeat_renewal_extends_lease(pg_session_factory):
    """Test 2: Heartbeat renewal updates lease_expires_at and heartbeat_at."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Heartbeat test", workflow_status=WorkflowStatus.QUEUED)
        db.add(wf)
        db.commit()

        job = claim_next_job(db, worker_id="worker-hb", lease_duration_seconds=5)
        assert job is not None
        initial_expires = job.lease_expires_at

        # Renew heartbeat
        future_time = utc_now() + timedelta(seconds=1)
        new_expires = renew_heartbeat(
            db=db,
            workflow_id=job.workflow_id,
            worker_id=job.lease_owner,
            lease_generation=job.lease_generation,
            lease_duration_seconds=10,
            now=future_time,
        )

        assert new_expires > initial_expires
        refreshed = db.query(Workflow).filter_by(id=job.workflow_id).first()
        assert refreshed.lease_expires_at == new_expires
        assert refreshed.heartbeat_at == future_time


def test_expired_lease_reclaim_increments_generation(pg_session_factory):
    """Test 3: Expired RUNNING workflow is reclaimed with incremented lease_generation."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Crash test", workflow_status=WorkflowStatus.QUEUED)
        db.add(wf)
        db.commit()

        # Worker A claims with 2-second lease
        job_a = claim_next_job(db, worker_id="worker-A", lease_duration_seconds=2)
        assert job_a.lease_generation == 1
        assert job_a.lease_owner == "worker-A"

        # Simulate time passing beyond lease expiry
        simulated_now = utc_now() + timedelta(seconds=5)

        # Worker B polls after Worker A lease expired
        job_b = claim_next_job(
            db,
            worker_id="worker-B",
            lease_duration_seconds=10,
            now=simulated_now,
        )

        assert job_b is not None
        assert job_b.workflow_id == job_a.workflow_id
        assert job_b.lease_owner == "worker-B"
        assert job_b.lease_generation == 2  # Incremented generation!


def test_stale_heartbeat_rejected(pg_session_factory):
    """Test 4: Stale worker cannot renew heartbeat after lease was reclaimed."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Stale heartbeat test", workflow_status=WorkflowStatus.QUEUED)
        db.add(wf)
        db.commit()

        job_a = claim_next_job(db, worker_id="worker-A", lease_duration_seconds=2)

        # Worker B reclaims job with generation 2
        simulated_now = utc_now() + timedelta(seconds=5)
        job_b = claim_next_job(
            db, worker_id="worker-B", lease_duration_seconds=10, now=simulated_now
        )
        assert job_b.lease_generation == 2

        # Stale Worker A attempts to renew heartbeat with generation 1
        with pytest.raises(LeaseLostError):
            renew_heartbeat(
                db=db,
                workflow_id=job_a.workflow_id,
                worker_id="worker-A",
                lease_generation=1,
                now=simulated_now,
            )


def test_stale_cas_transition_rejected(pg_session_factory):
    """Test 5: Stale worker compare-and-swap state transition is blocked by fencing."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="Fencing test", workflow_status=WorkflowStatus.QUEUED)
        db.add(wf)
        db.commit()

        job_a = claim_next_job(db, worker_id="worker-A", lease_duration_seconds=2)

        # Worker B reclaims job with generation 2
        simulated_now = utc_now() + timedelta(seconds=5)
        claim_next_job(db, worker_id="worker-B", lease_duration_seconds=10, now=simulated_now)

        # Stale Worker A attempts to mark workflow COMPLETED using generation 1
        with pytest.raises(FencingError):
            transition_workflow_status(
                db=db,
                workflow_id=job_a.workflow_id,
                worker_id="worker-A",
                lease_generation=1,
                expected_status=WorkflowStatus.RUNNING,
                new_status=WorkflowStatus.COMPLETED,
            )

        # Invariant: Database still records RUNNING owned by Worker B
        current_wf = db.query(Workflow).filter_by(id=job_a.workflow_id).first()
        assert current_wf.workflow_status == WorkflowStatus.RUNNING
        assert current_wf.lease_owner == "worker-B"
        assert current_wf.lease_generation == 2


def test_cannot_revive_expired_lease_with_heartbeat(pg_session_factory):
    """Test 6: Expired lease cannot be extended via heartbeat once eligible for reclaim."""
    with pg_session_factory() as db:
        wf = Workflow(user_task="No revive test", workflow_status=WorkflowStatus.QUEUED)
        db.add(wf)
        db.commit()

        job = claim_next_job(db, worker_id="worker-lazy", lease_duration_seconds=2)

        # Simulate attempting heartbeat after expiry
        expired_time = utc_now() + timedelta(seconds=10)
        with pytest.raises(LeaseLostError):
            renew_heartbeat(
                db=db,
                workflow_id=job.workflow_id,
                worker_id="worker-lazy",
                lease_generation=job.lease_generation,
                now=expired_time,
            )
