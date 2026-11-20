"""Standalone Mock Payment API FastAPI application."""

from fastapi import FastAPI

from app.mock_services.payment.routes import oracle_router, router, test_control_router


def create_payment_app() -> FastAPI:
    app = FastAPI(
        title="Mock Payment Service",
        description="Simulates an external payment gateway with idempotency and fault injection.",
        version="1.0.0",
    )
    # Business API endpoints
    app.include_router(router)
    # Test-only Oracle endpoints
    app.include_router(oracle_router)
    # Test control endpoints
    app.include_router(test_control_router)
    return app


payment_app = create_payment_app()
