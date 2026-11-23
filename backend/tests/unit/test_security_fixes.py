"""Unit tests verifying security and configuration hardening fixes."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from google.genai.errors import APIError

from app.core.config import EnvironmentType, Settings
from app.llm.gemini import GeminiLLMAdapter
from app.main import app


def test_cors_explicit_allowed_origins():
    """Verify CORS permits Vite localhost origins and rejects arbitrary origins."""
    client = TestClient(app)

    # 1. localhost:5173 is allowed
    res_local = client.options(
        "/api/workflows",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert res_local.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert res_local.headers.get("access-control-allow-credentials") == "true"

    # 2. 127.0.0.1:5173 is allowed
    res_ip = client.options(
        "/api/workflows",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert res_ip.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    # 3. Arbitrary/untrusted origin is rejected
    res_bad = client.options(
        "/api/workflows",
        headers={
            "Origin": "http://untrusted-external-site.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert res_bad.headers.get("access-control-allow-origin") is None


def test_docker_compose_loopback_postgres():
    """Verify docker-compose.yml binds PostgreSQL exclusively to 127.0.0.1."""
    compose_path = Path(__file__).resolve().parents[3] / "docker-compose.yml"
    assert compose_path.exists(), "docker-compose.yml not found"
    content = compose_path.read_text(encoding="utf-8")
    assert "127.0.0.1:15432:5432" in content
    assert '  - "5432:5432"' not in content
    assert '  - "15432:5432"' not in content


def test_production_settings_validation():
    """Verify production environment rejects insecure defaults while dev accepts them."""
    # Development mode accepts default dev configuration
    dev_settings = Settings(ENVIRONMENT=EnvironmentType.DEVELOPMENT)
    assert dev_settings.ENVIRONMENT == EnvironmentType.DEVELOPMENT
    assert dev_settings.SECRET_KEY == "dev_secret_key_change_me"

    # Production mode rejects default SECRET_KEY
    with pytest.raises(ValueError, match="SECRET_KEY must be securely configured"):
        Settings(
            ENVIRONMENT=EnvironmentType.PRODUCTION,
            SECRET_KEY="dev_secret_key_change_me",
            DATABASE_URL="postgresql+psycopg://app:secret@db.prod.internal:5432/proddb",
        )

    # Production mode rejects dev DATABASE_URL
    with pytest.raises(ValueError, match="DATABASE_URL must not use dev credentials"):
        Settings(
            ENVIRONMENT=EnvironmentType.PRODUCTION,
            SECRET_KEY="a_very_secure_production_random_secret_key",
            DATABASE_URL="postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:5432/outcomeproof",
        )

    # Production mode accepts properly configured production secrets and database URL
    prod_settings = Settings(
        ENVIRONMENT=EnvironmentType.PRODUCTION,
        SECRET_KEY="a_very_secure_production_random_secret_key",
        DATABASE_URL="postgresql+psycopg://app_prod:prod_pw@remote-cluster.internal:5432/proddb",
    )
    assert prod_settings.ENVIRONMENT == EnvironmentType.PRODUCTION
    assert prod_settings.SECRET_KEY == "a_very_secure_production_random_secret_key"


@pytest.mark.asyncio
async def test_llm_error_sanitization_apierror():
    """Verify Gemini APIError sanitizes sensitive URLs and headers from persisted error_message."""
    adapter = GeminiLLMAdapter(api_key="mock_key", max_retries=1)

    sensitive_leak = "Resource exhausted at https://api.internal/key=secret_12345"
    mock_error = APIError(code=400, response_json={"error": {"message": sensitive_leak}})
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = mock_error

    with patch.object(adapter, "_get_client", return_value=mock_client):
        resp = await adapter.extract_intent("Refund order ORD-101")
        assert resp.status == "failed"
        assert resp.error_message == "GeminiAPIError(code=400)"
        assert "secret_12345" not in (resp.error_message or "")
        assert "https://" not in (resp.error_message or "")


@pytest.mark.asyncio
async def test_llm_error_sanitization_generic_exception():
    """Verify generic exception sanitizes raw sensitive traceback from persisted error_message."""
    adapter = GeminiLLMAdapter(api_key="mock_key", max_retries=1)

    sensitive_exception = RuntimeError(
        "Connection refused to https://secret-cluster.internal with Bearer token_xyz"
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = sensitive_exception

    with patch.object(adapter, "_get_client", return_value=mock_client):
        resp = await adapter.extract_intent("Refund order ORD-101")
        assert resp.status == "failed"
        assert resp.error_message == "LLMProviderError(RuntimeError)"
        assert "token_xyz" not in (resp.error_message or "")
        assert "secret-cluster" not in (resp.error_message or "")


def test_cors_origins_parsing_and_defaults(monkeypatch):
    """Verify CORS_ORIGINS parses comma-separated lists and trims whitespace."""
    # 1. Default fallback
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    s_default = Settings()
    assert s_default.CORS_ORIGINS == ["http://localhost:5173", "http://127.0.0.1:5173"]

    # 2. Comma-separated list with whitespace trimming and trailing slash normalization
    s_custom = Settings(
        CORS_ORIGINS=(
            " http://localhost:5173 , http://127.0.0.1:5173/ , https://staging.outcomeproof.dev "
        )
    )
    assert s_custom.CORS_ORIGINS == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://staging.outcomeproof.dev",
    ]


@pytest.mark.parametrize(
    ("invalid_val", "expected_err"),
    [
        ("*", r"Wildcard '\*' origin is not allowed"),
        ("http://localhost:5173, *", r"Wildcard '\*' origin is not allowed"),
        ("localhost:5173", "must start with 'http://' or 'https://'"),
        ("http://localhost:5173, ", "contains an empty origin entry"),
        (",http://localhost:5173", "contains an empty origin entry"),
        ("http://localhost:5173,,http://127.0.0.1:5173", "contains an empty origin entry"),
        ("", "cannot be empty"),
        ("   ", "cannot be empty"),
    ],
)
def test_cors_origins_rejection_of_invalid_values(invalid_val, expected_err):
    """Verify CORS_ORIGINS rejects wildcards, empty entries, and malformed origins."""
    with pytest.raises(ValueError, match=expected_err):
        Settings(CORS_ORIGINS=invalid_val)
