"""Global test configuration and fixtures."""

import os
import sys
import threading
import time

import pytest
import uvicorn
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Ensure backend directory is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.db.base import Base
from app.mock_services.order.app import order_app
from app.mock_services.order.models import order_store
from app.mock_services.payment.app import payment_app
from app.mock_services.payment.models import payment_store
from app.mock_services.payment.routes import idempotency_store


@pytest.fixture(scope="session")
def test_engine():
    """Isolated in-memory SQLite database engine for model unit testing."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def db_session(test_engine) -> Session:
    """Provides a fresh transactional database session per test."""
    connection = test_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(bind=connection)()

    yield session

    session.close()
    if transaction.is_active:
        transaction.rollback()
    connection.close()


@pytest.fixture(autouse=True)
def reset_mock_services():
    """Resets in-memory stores between every test."""
    payment_store.reset()
    idempotency_store.clear()
    order_store.reset()
    yield
    payment_store.reset()
    idempotency_store.clear()
    order_store.reset()


@pytest.fixture
async def payment_client() -> AsyncClient:
    """Async HTTP client bound to the Mock Payment API."""
    async with AsyncClient(
        transport=ASGITransport(app=payment_app),
        base_url="http://test-payment",
    ) as client:
        yield client


@pytest.fixture
async def order_client() -> AsyncClient:
    """Async HTTP client bound to the Mock Order API."""
    async with AsyncClient(
        transport=ASGITransport(app=order_app),
        base_url="http://test-order",
    ) as client:
        yield client


class UvicornTestServer(uvicorn.Server):
    """Uvicorn server running in a background thread for real HTTP tests."""

    def install_signal_handlers(self):
        pass


@pytest.fixture(scope="session")
def live_payment_server_url():
    """Spins up a real live Uvicorn HTTP server on 127.0.0.1:8019 for network testing."""
    config = uvicorn.Config(
        app=payment_app,
        host="127.0.0.1",
        port=8019,
        log_level="error",
    )
    server = UvicornTestServer(config=config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait for server to bind and accept connections
    time.sleep(0.5)
    yield "http://127.0.0.1:8019"
    server.should_exit = True
    thread.join(timeout=1.0)


@pytest.fixture
async def live_payment_client(live_payment_server_url) -> AsyncClient:
    """Real HTTP client communicating over TCP to the live payment server."""
    async with AsyncClient(base_url=live_payment_server_url) as client:
        yield client
