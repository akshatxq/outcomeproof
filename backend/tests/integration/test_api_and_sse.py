"""Integration tests for User-Facing REST API, Client Idempotency, and SSE Streaming."""

import os
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes.workflows import get_order_service_client
from app.core.config import settings
from app.db.base import Base, utc_now
from app.db.models.audit import AuditEvent
from app.db.models.enums import WorkflowStatus
from app.db.models.workflow import Workflow
from app.db.session import set_session_factory
from app.main import app
from app.mock_services.order.app import order_app
from app.mock_services.order.models import order_store
from app.mock_services.payment.models import payment_store

PG_TEST_URL = os.environ.get("TEST_DATABASE_URL", settings.TEST_DATABASE_URL)


@pytest.fixture(scope="module")
def pg_session_factory():
    engine = create_engine(PG_TEST_URL, pool_size=10, max_overflow=20)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    set_session_factory(factory)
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


@pytest.fixture
async def api_client():
    async def override_order_client():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=order_app),
            base_url="http://test-order",
        ) as client:
            yield client

    app.dependency_overrides[get_order_service_client] = override_order_client
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    app.dependency_overrides.pop(get_order_service_client, None)


@pytest.mark.asyncio
async def test_create_workflow_idempotency_and_replay(api_client, pg_session_factory):
    """Test 1: Idempotent creation replays existing workflow; conflict returns 409."""
    key = f"key_test_{uuid.uuid4().hex[:8]}"
    payload = {"prompt": "Please refund order ORD-101"}

    # 1. First creation request -> HTTP 201 Created
    resp1 = await api_client.post(
        "/api/workflows",
        json=payload,
        headers={"Idempotency-Key": key},
    )
    assert resp1.status_code == 201
    data1 = resp1.json()
    wf_id = data1["id"]
    assert data1["workflow_status"] == "QUEUED"
    assert len(data1["operations"]) == 2
    assert len(data1["audit_events"]) >= 1
    assert data1["audit_events"][0]["event_type"] == "workflow_created"

    # 2. Replay with identical prompt and key -> Replays exact same workflow
    resp2 = await api_client.post(
        "/api/workflows",
        json=payload,
        headers={"Idempotency-Key": key},
    )
    assert resp2.status_code in (200, 201)
    data2 = resp2.json()
    assert data2["id"] == wf_id

    # 3. Mismatched prompt with same key -> HTTP 409 Conflict
    resp3 = await api_client.post(
        "/api/workflows",
        json={"prompt": "Please refund order ORD-102 instead"},
        headers={"Idempotency-Key": key},
    )
    assert resp3.status_code == 409
    problem = resp3.json()
    assert problem["status"] == 409
    assert "Idempotency key reused with different request payload" in problem["detail"]


@pytest.mark.asyncio
async def test_workflow_list_and_detail(api_client, pg_session_factory):
    """Test 2: Workflow list, pagination, and detail inspection."""
    # Create 2 workflows
    for i in range(2):
        key = f"key_list_{i}_{uuid.uuid4().hex[:6]}"
        resp = await api_client.post(
            "/api/workflows",
            json={"prompt": "Please refund order ORD-101"},
            headers={"Idempotency-Key": key},
        )
        assert resp.status_code == 201

    # List workflows
    list_resp = await api_client.get("/api/workflows?limit=10")
    assert list_resp.status_code == 200
    data = list_resp.json()
    assert data["total"] >= 2
    assert len(data["items"]) >= 2
    wf_id = data["items"][0]["id"]

    # Detail view
    detail_resp = await api_client.get(f"/api/workflows/{wf_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == wf_id
    assert "operations" in detail
    assert "claims" in detail
    assert "audit_events" in detail

    # 404 for unknown workflow
    unknown_resp = await api_client.get(f"/api/workflows/{uuid.uuid4()}")
    assert unknown_resp.status_code == 404


@pytest.mark.asyncio
async def test_resume_workflow_eligibility_rules(api_client, pg_session_factory):
    """Test 3: Resume rejection on invalid states vs atomic recovery of NEEDS_ATTENTION."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="Test resume",
            workflow_status=WorkflowStatus.COMPLETED,
            lease_owner="worker-1",
            lease_generation=1,
        )
        db.add(wf)
        db.commit()
        wf_id = wf.id

    # 1. COMPLETED cannot be resumed -> 409
    resp = await api_client.post(f"/api/workflows/{wf_id}/resume")
    assert resp.status_code == 409
    assert "COMPLETED" in resp.json()["detail"]

    # 2. RUNNING with active lease cannot be resumed -> 409
    with pg_session_factory() as db:
        wf = db.query(Workflow).filter_by(id=wf_id).first()
        wf.workflow_status = WorkflowStatus.RUNNING
        wf.lease_expires_at = utc_now() + timedelta(seconds=60)
        db.commit()

    resp = await api_client.post(f"/api/workflows/{wf_id}/resume")
    assert resp.status_code == 409
    assert "active worker lease" in resp.json()["detail"]

    # 3. NEEDS_ATTENTION can be safely resumed -> 200 QUEUED with incremented generation
    with pg_session_factory() as db:
        wf = db.query(Workflow).filter_by(id=wf_id).first()
        wf.workflow_status = WorkflowStatus.NEEDS_ATTENTION
        wf.lease_generation = 2
        db.commit()

    resp = await api_client.post(f"/api/workflows/{wf_id}/resume")
    assert resp.status_code == 200
    resumed = resp.json()
    assert resumed["workflow_status"] == "QUEUED"
    assert resumed["lease_generation"] == 3
    # Verify audit event emitted
    assert any(e["event_type"] == "workflow_resumed" for e in resumed["audit_events"])


@pytest.mark.asyncio
async def test_sse_event_streaming_and_reconnection(api_client, pg_session_factory):
    """Test 4: SSE gapless replay using Last-Event-ID cursor and ordering."""
    with pg_session_factory() as db:
        wf = Workflow(
            user_task="SSE test",
            workflow_status=WorkflowStatus.COMPLETED,
            lease_generation=1,
        )
        db.add(wf)
        db.flush()

        # Add 3 ordered audit events
        e1 = AuditEvent(workflow_id=wf.id, event_type="step_1", details={"msg": "first"})
        e2 = AuditEvent(workflow_id=wf.id, event_type="step_2", details={"msg": "second"})
        e3 = AuditEvent(workflow_id=wf.id, event_type="step_3", details={"msg": "third"})
        db.add_all([e1, e2, e3])
        db.commit()
        e1_id, e2_id, e3_id = e1.id, e2.id, e3.id
        wf_id = wf.id

    # 1. Connect without cursor -> receives all events in order
    resp = await api_client.get(f"/api/workflows/{wf_id}/events")
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    text = resp.text
    assert f"id: {e1_id}" in text
    assert f"id: {e2_id}" in text
    assert f"id: {e3_id}" in text

    # 2. Reconnect with Last-Event-ID = e1_id -> skips e1 and receives e2 and e3
    resp_recon = await api_client.get(
        f"/api/workflows/{wf_id}/events",
        headers={"Last-Event-ID": str(e1_id)},
    )
    assert resp_recon.status_code == 200
    recon_text = resp_recon.text
    assert f"id: {e1_id}" not in recon_text
    assert f"id: {e2_id}" in recon_text
    assert f"id: {e3_id}" in recon_text


@pytest.mark.asyncio
async def test_validation_errors(api_client):
    """Test 5: Request validation errors return RFC 7807 problem details."""
    # Short prompt (< 3 chars)
    resp = await api_client.post(
        "/api/workflows",
        json={"prompt": "ab"},
        headers={"Idempotency-Key": "valid_key"},
    )
    assert resp.status_code == 422
    err = resp.json()
    assert err["status"] == 422
    assert "detail" in err

    # Missing Idempotency-Key
    resp2 = await api_client.post(
        "/api/workflows",
        json={"prompt": "Please refund order ORD-101"},
    )
    assert resp2.status_code == 422
