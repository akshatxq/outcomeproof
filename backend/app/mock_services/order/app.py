"""Standalone Mock Order API FastAPI application."""

from fastapi import FastAPI

from app.mock_services.order.routes import oracle_router, router, test_control_router


def create_order_app() -> FastAPI:
    app = FastAPI(
        title="Mock Order Service",
        description="Simulates an internal order management system.",
        version="1.0.0",
    )
    app.include_router(router)
    app.include_router(oracle_router)
    app.include_router(test_control_router)
    return app


order_app = create_order_app()
