"""Unit tests for strict LLM execution mode enforcement and provider selection."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes.workflows import create_workflow
from app.api.schemas import WorkflowCreateRequest
from app.core.config import settings
from app.llm.base import LLMResponse


@pytest.mark.asyncio
async def test_live_mode_without_key_raises_config_error_and_never_selects_replay():
    """Verify LIVE mode without GEMINI_API_KEY fails immediately and NEVER falls back to Replay."""
    mock_db = MagicMock()
    mock_db.query.return_value.filter_by.return_value.first.return_value = None

    payload = WorkflowCreateRequest(prompt="Refund order ORD-101")

    with (
        patch.object(settings, "DEFAULT_EXECUTION_MODE", "LIVE"),
        patch.object(settings, "GEMINI_API_KEY", None),
        patch("app.api.routes.workflows.ReplayLLMAdapter") as mock_replay,
        patch("app.api.routes.workflows.GeminiLLMAdapter") as mock_gemini,
    ):
        with pytest.raises(HTTPException) as exc_info:
            await create_workflow(
                payload=payload,
                idempotency_key="test_idem_live_no_key",
                db=mock_db,
                order_client=AsyncMock(),
            )

        assert exc_info.value.status_code == 500
        assert "DEFAULT_EXECUTION_MODE is set to 'LIVE'" in exc_info.value.detail
        assert "GEMINI_API_KEY is not configured" in exc_info.value.detail
        # Invariant: Replay must NEVER be called
        mock_replay.assert_not_called()
        mock_gemini.assert_not_called()


@pytest.mark.asyncio
async def test_live_mode_with_key_selects_gemini():
    """Verify LIVE mode with GEMINI_API_KEY explicitly instantiates GeminiLLMAdapter."""
    mock_db = MagicMock()
    mock_db.query.return_value.filter_by.return_value.first.return_value = None

    payload = WorkflowCreateRequest(prompt="Refund order ORD-101")
    fake_llm_response = LLMResponse(
        content='{"intent": "refund_order", "entities": {"order_id": "ORD-101"}}',
        provider="google",
        model_id="gemini-3.5-flash-lite",
        prompt_version="intent_v1.0",
        latency_ms=1200,
        status="success",
    )

    with (
        patch.object(settings, "DEFAULT_EXECUTION_MODE", "LIVE"),
        patch.object(settings, "GEMINI_API_KEY", "mock_gemini_key_12345"),
        patch.object(settings, "GEMINI_MODEL_ID", "gemini-3.5-flash-lite"),
        patch("app.api.routes.workflows.GeminiLLMAdapter") as mock_gemini_cls,
        patch("app.api.routes.workflows.ReplayLLMAdapter") as mock_replay_cls,
        patch("app.api.routes.workflows.IntentValidator.validate") as mock_validator,
        patch("app.api.routes.workflows.OperationPlanner.build_plan"),
    ):
        mock_gemini_instance = MagicMock()
        mock_gemini_instance.extract_intent = AsyncMock(return_value=fake_llm_response)
        mock_gemini_cls.return_value = mock_gemini_instance

        # Stop execution before database insert
        mock_validator.side_effect = RuntimeError("Stop after adapter check")

        with pytest.raises(HTTPException) as exc_info:
            await create_workflow(
                payload=payload,
                idempotency_key="test_idem_live_with_key",
                db=mock_db,
                order_client=AsyncMock(),
            )

        assert exc_info.value.status_code == 422
        assert "Stop after adapter check" in exc_info.value.detail

        mock_gemini_cls.assert_called_once_with(
            api_key="mock_gemini_key_12345",
            model_id="gemini-3.5-flash-lite",
        )
        mock_replay_cls.assert_not_called()


@pytest.mark.asyncio
async def test_replay_mode_explicitly_selects_replay():
    """Verify REPLAY mode explicitly instantiates ReplayLLMAdapter."""
    mock_db = MagicMock()
    mock_db.query.return_value.filter_by.return_value.first.return_value = None

    payload = WorkflowCreateRequest(prompt="Refund order ORD-101")
    fake_llm_response = LLMResponse(
        content='{"intent": "refund_order", "entities": {"order_id": "ORD-101"}}',
        provider="replay",
        model_id="replay-deterministic-v1",
        prompt_version="intent_v1.0",
        latency_ms=1,
        status="success",
    )

    with (
        patch.object(settings, "DEFAULT_EXECUTION_MODE", "REPLAY"),
        patch("app.api.routes.workflows.ReplayLLMAdapter") as mock_replay_cls,
        patch("app.api.routes.workflows.GeminiLLMAdapter") as mock_gemini_cls,
        patch("app.api.routes.workflows.IntentValidator.validate") as mock_validator,
    ):
        mock_replay_instance = MagicMock()
        mock_replay_instance.extract_intent = AsyncMock(return_value=fake_llm_response)
        mock_replay_cls.return_value = mock_replay_instance

        # Stop execution before database insert
        mock_validator.side_effect = RuntimeError("Stop after adapter check")

        with pytest.raises(HTTPException) as exc_info:
            await create_workflow(
                payload=payload,
                idempotency_key="test_idem_replay",
                db=mock_db,
                order_client=AsyncMock(),
            )

        assert exc_info.value.status_code == 422
        assert "Stop after adapter check" in exc_info.value.detail

        mock_replay_cls.assert_called_once_with()
        mock_gemini_cls.assert_not_called()


@pytest.mark.asyncio
async def test_unsupported_execution_mode_raises_config_error():
    """Verify any unsupported DEFAULT_EXECUTION_MODE raises a clear HTTP 500 error."""
    mock_db = MagicMock()
    mock_db.query.return_value.filter_by.return_value.first.return_value = None

    payload = WorkflowCreateRequest(prompt="Refund order ORD-101")

    with (
        patch.object(settings, "DEFAULT_EXECUTION_MODE", "INVALID_MODE"),
        patch("app.api.routes.workflows.ReplayLLMAdapter") as mock_replay,
        patch("app.api.routes.workflows.GeminiLLMAdapter") as mock_gemini,
    ):
        with pytest.raises(HTTPException) as exc_info:
            await create_workflow(
                payload=payload,
                idempotency_key="test_idem_invalid",
                db=mock_db,
                order_client=AsyncMock(),
            )

        assert exc_info.value.status_code == 500
        assert "Unsupported DEFAULT_EXECUTION_MODE 'INVALID_MODE'" in exc_info.value.detail
        mock_replay.assert_not_called()
        mock_gemini.assert_not_called()
