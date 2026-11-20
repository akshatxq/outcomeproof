"""Unit tests for SQLAlchemy models, constraints, and cascading."""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models.attempt import OperationAttempt
from app.db.models.enums import WorkflowStatus
from app.db.models.operation import Operation
from app.db.models.workflow import Workflow


def test_create_workflow_defaults(db_session):
    workflow = Workflow(
        user_task="Refund order ORD-101 and update its status",
        intent="refund_order",
    )
    db_session.add(workflow)
    db_session.commit()
    db_session.refresh(workflow)

    assert isinstance(workflow.id, uuid.UUID)
    assert workflow.workflow_status == WorkflowStatus.QUEUED
    assert workflow.lease_generation == 0
    assert workflow.lease_owner is None
    assert workflow.created_at is not None


def test_unique_step_key_constraint(db_session):
    workflow = Workflow(user_task="Test duplicate steps")
    db_session.add(workflow)
    db_session.commit()

    op1 = Operation(
        workflow_id=workflow.id,
        step_key="refund_step",
        operation_type="refund_payment",
        spec_version="1.0",
        operation_alias="op_1",
        arguments={"amount": 50.0},
        idempotency_key="key_1",
        external_reference="ref_1",
    )
    db_session.add(op1)
    db_session.commit()

    # Attempt to insert same step_key in same workflow
    op2 = Operation(
        workflow_id=workflow.id,
        step_key="refund_step",  # DUPLICATE
        operation_type="refund_payment",
        spec_version="1.0",
        operation_alias="op_2",
        arguments={"amount": 50.0},
        idempotency_key="key_2",
        external_reference="ref_2",
    )
    db_session.add(op2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_unique_attempt_number_constraint(db_session):
    workflow = Workflow(user_task="Test attempt numbering")
    db_session.add(workflow)
    db_session.commit()

    op = Operation(
        workflow_id=workflow.id,
        step_key="refund_step",
        operation_type="refund_payment",
        spec_version="1.0",
        operation_alias="op_1",
        idempotency_key="key_1",
        external_reference="ref_1",
    )
    db_session.add(op)
    db_session.commit()

    att1 = OperationAttempt(
        operation_id=op.id,
        attempt_no=1,
        request_url="http://payment/refunds",
        outcome="response_received",
        started_at=workflow.created_at,
    )
    db_session.add(att1)
    db_session.commit()

    # Duplicate attempt_no for same operation
    att2 = OperationAttempt(
        operation_id=op.id,
        attempt_no=1,  # DUPLICATE
        request_url="http://payment/refunds",
        outcome="timeout",
        started_at=workflow.created_at,
    )
    db_session.add(att2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_cascading_delete(db_session):
    workflow = Workflow(user_task="Test cascade delete")
    db_session.add(workflow)
    db_session.commit()

    op = Operation(
        workflow_id=workflow.id,
        step_key="refund_step",
        operation_type="refund_payment",
        spec_version="1.0",
        operation_alias="op_1",
        idempotency_key="key_1",
        external_reference="ref_1",
    )
    db_session.add(op)
    db_session.commit()

    # Delete workflow
    db_session.delete(workflow)
    db_session.commit()

    # Operation must be deleted automatically
    remaining_ops = db_session.query(Operation).filter_by(workflow_id=workflow.id).all()
    assert len(remaining_ops) == 0
