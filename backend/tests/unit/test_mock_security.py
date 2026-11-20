"""Security and gating tests for Mock API test-control and oracle endpoints."""

from fastapi.testclient import TestClient

from app.main import app as backend_app
from app.mock_services.order.app import create_order_app
from app.mock_services.payment.app import create_payment_app


def test_mock_endpoints_disabled_by_default():
    """Verify that default (dev/prod) configuration returns 404 for oracle and test-control."""
    p_app = create_payment_app(enable_test_endpoints=False)
    o_app = create_order_app(enable_test_endpoints=False)

    with TestClient(p_app) as client:
        # Oracle and test-control must return 404
        assert client.get("/oracle/payments/PAY-101/refunds").status_code == 404
        assert client.post("/test-control/reset").status_code == 404
        assert client.post("/test-control/seed", json={"payment_id": "P"}).status_code == 404
        assert client.post("/test-control/fault", json={"fault_type": "none"}).status_code == 404
        # Standard business routes and health check must remain available
        assert client.get("/health").status_code == 200
        assert client.get("/payments/PAY-101").status_code == 200

    with TestClient(o_app) as client:
        assert client.get("/oracle/orders/ORD-101").status_code == 404
        assert client.post("/test-control/reset").status_code == 404
        assert (
            client.post("/test-control/seed", json={"order_id": "O", "payment_id": "P"}).status_code
            == 404
        )
        assert client.get("/health").status_code == 200
        assert client.get("/orders/ORD-101").status_code == 200


def test_mock_endpoints_enabled_explicitly():
    """Verify that explicit test mode enables oracle and test-control endpoints."""
    p_app = create_payment_app(enable_test_endpoints=True)
    o_app = create_order_app(enable_test_endpoints=True)

    with TestClient(p_app) as client:
        assert client.get("/oracle/payments/PAY-101/refunds").status_code == 200
        assert client.post("/test-control/reset").status_code == 200

    with TestClient(o_app) as client:
        assert client.get("/oracle/orders/ORD-101").status_code == 200
        assert client.post("/test-control/reset").status_code == 200


def test_production_backend_never_exposes_oracle():
    """Verify production backend application never exposes oracle or test-control routes."""
    with TestClient(backend_app) as client:
        assert client.get("/oracle/payments/PAY-101/refunds").status_code == 404
        assert client.post("/test-control/reset").status_code == 404
        assert client.get("/api/oracle/payments/PAY-101/refunds").status_code == 404
        assert client.post("/api/test-control/reset").status_code == 404
