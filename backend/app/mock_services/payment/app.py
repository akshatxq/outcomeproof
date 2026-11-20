"""Standalone Mock Payment API FastAPI application."""

import os
from typing import Optional

from fastapi import FastAPI

from app.core.config import settings
from app.mock_services.payment.routes import oracle_router, router, test_control_router


def create_payment_app(enable_test_endpoints: Optional[bool] = None) -> FastAPI:
    if enable_test_endpoints is None:
        val = os.getenv("ENABLE_MOCK_TEST_ENDPOINTS")
        if val is not None:
            enable_test_endpoints = val.lower() in ("1", "true", "yes")
        else:
            enable_test_endpoints = settings.ENABLE_MOCK_TEST_ENDPOINTS

    app = FastAPI(
        title="Mock Payment Service",
        description="Simulates an external payment gateway with idempotency and fault injection.",
        version="1.0.0",
    )
    # Business API endpoints
    app.include_router(router)

    # Test-only Oracle and control endpoints (strictly gated)
    if enable_test_endpoints:
        app.include_router(oracle_router)
        app.include_router(test_control_router)

    @app.get("/health", tags=["Health"])
    def health_check():
        return {"status": "healthy", "service": "mock-payment"}

    return app


payment_app = create_payment_app()
