"""Live Gemini API adapter with bounded transient error retries."""

import asyncio
import logging
import time
from typing import Optional

from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.core.config import settings
from app.llm.base import LLMResponse
from app.llm.prompts.intent_v1 import (
    INTENT_USER_PROMPT_TEMPLATE,
    PROMPT_VERSION,
    SYSTEM_INSTRUCTION,
)

logger = logging.getLogger("outcomeproof.llm.gemini")


_UNSET = object()


class GeminiLLMAdapter:
    """Invokes Google Gemini API with bounded retries for transient failures."""

    def __init__(
        self,
        api_key: Optional[str] = _UNSET,  # type: ignore[assignment]
        model_id: Optional[str] = None,
        max_retries: int = 3,
    ):
        self.api_key = settings.GEMINI_API_KEY if api_key is _UNSET else api_key
        self.model_id = model_id or settings.GEMINI_MODEL_ID
        self.prompt_version = PROMPT_VERSION
        self.max_retries = max_retries
        self._client: Optional[genai.Client] = None

    def _get_client(self) -> genai.Client:
        """Lazily initialize Google GenAI client to avoid failing on startup without key."""
        if not self.api_key or self.api_key == "your_gemini_api_key_here":
            raise ValueError(
                "GEMINI_API_KEY is not configured. "
                "Set GEMINI_API_KEY in environment or use REPLAY mode."
            )
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    async def extract_intent(self, user_task: str) -> LLMResponse:
        """Invokes Gemini model to extract intent JSON with bounded retries."""
        client = self._get_client()
        prompt = INTENT_USER_PROMPT_TEMPLATE.format(user_task=user_task)

        attempt = 0
        last_error = None

        while attempt < self.max_retries:
            start_time = time.perf_counter()
            attempt += 1
            try:
                # Synchronous client call offloaded to thread to preserve async event loop
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=self.model_id,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION,
                        response_mime_type="application/json",
                        temperature=0.0,
                    ),
                )
                latency_ms = int((time.perf_counter() - start_time) * 1000)

                # Extract token usage if available
                input_tokens = None
                output_tokens = None
                if hasattr(response, "usage_metadata") and response.usage_metadata:
                    input_tokens = response.usage_metadata.prompt_token_count
                    output_tokens = response.usage_metadata.candidates_token_count

                return LLMResponse(
                    content=response.text or "",
                    raw_response=response,
                    provider="google",
                    model_id=self.model_id,
                    prompt_version=self.prompt_version,
                    latency_ms=latency_ms,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    status="success",
                )

            except APIError as e:
                latency_ms = int((time.perf_counter() - start_time) * 1000)
                last_error = e
                # Check for transient rate limit (429) or server errors (503)
                if e.code in (429, 503) and attempt < self.max_retries:
                    backoff = 0.5 * (2 ** (attempt - 1))
                    await asyncio.sleep(backoff)
                    continue

                logger.warning(f"Gemini APIError (status code {e.code}) during intent extraction")
                safe_msg = f"GeminiAPIError(code={e.code})" if e.code else "GeminiAPIError"
                return LLMResponse(
                    content="",
                    provider="google",
                    model_id=self.model_id,
                    prompt_version=self.prompt_version,
                    latency_ms=latency_ms,
                    status="rate_limited" if e.code == 429 else "failed",
                    error_message=safe_msg,
                )

            except Exception as e:
                latency_ms = int((time.perf_counter() - start_time) * 1000)
                last_error = e
                if attempt < self.max_retries:
                    await asyncio.sleep(0.5)
                    continue

                logger.error(
                    f"Unexpected error of type {type(e).__name__} invoking Gemini API",
                    exc_info=True,
                )
                safe_msg = f"LLMProviderError({type(e).__name__})"
                return LLMResponse(
                    content="",
                    provider="google",
                    model_id=self.model_id,
                    prompt_version=self.prompt_version,
                    latency_ms=latency_ms,
                    status="failed",
                    error_message=safe_msg,
                )

        raise RuntimeError(f"Exceeded max retries for Gemini API: {last_error}")
