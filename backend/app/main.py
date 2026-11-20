"""OutcomeProof FastAPI Application entrypoint."""

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes.events import router as events_router
from app.api.routes.workflows import router as workflows_router
from app.core.config import settings
from app.core.errors import OutcomeProofError

app = FastAPI(
    title="OutcomeProof API",
    version="1.0.0",
    description="Evidence-based agent outcome verification and failure recovery engine.",
)

# Configure CORS with explicit allowed origins for Vite frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Formats standard HTTPExceptions as RFC 7807 Problem Details."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "type": "about:blank",
            "title": exc.detail if isinstance(exc.detail, str) else "HTTP Error",
            "status": exc.status_code,
            "detail": exc.detail,
            "instance": str(request.url),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Formats request validation errors as RFC 7807 Problem Details."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "type": "https://errors.outcomeproof.dev/validation-error",
            "title": "Unprocessable Request Entity",
            "status": status.HTTP_422_UNPROCESSABLE_ENTITY,
            "detail": exc.errors(),
            "instance": str(request.url),
        },
    )


@app.exception_handler(OutcomeProofError)
async def outcomeproof_error_handler(request: Request, exc: OutcomeProofError):
    """Formats domain exceptions as RFC 7807 Problem Details."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "type": f"https://errors.outcomeproof.dev/{exc.code.lower()}",
            "title": exc.code,
            "status": status.HTTP_400_BAD_REQUEST,
            "detail": exc.message,
            "instance": str(request.url),
        },
    )


@app.get("/health", tags=["Health"])
def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "outcomeproof-api"}


app.include_router(workflows_router, prefix="/api")
app.include_router(events_router, prefix="/api")
