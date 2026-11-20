"""Deterministic replay LLM adapter for offline tests and demos."""

import json
import re
import time
from typing import Dict, Optional

from app.llm.base import LLMResponse
from app.llm.prompts.intent_v1 import PROMPT_VERSION


class ReplayLLMAdapter:
    """Returns canned, deterministic intent outputs without external network dependencies."""

    def __init__(self, canned_responses: Optional[Dict[str, str]] = None):
        self.provider = "replay"
        self.model_id = "replay-deterministic-v1"
        self.prompt_version = PROMPT_VERSION
        self.canned_responses = canned_responses or {}

    async def extract_intent(self, user_task: str) -> LLMResponse:
        start_time = time.perf_counter()

        # Check explicit overrides
        if user_task in self.canned_responses:
            raw_content = self.canned_responses[user_task]
        else:
            raw_content = self._match_synthetic_intent(user_task)

        latency_ms = int((time.perf_counter() - start_time) * 1000)

        return LLMResponse(
            content=raw_content,
            provider=self.provider,
            model_id=self.model_id,
            prompt_version=self.prompt_version,
            latency_ms=latency_ms,
            input_tokens=25,
            output_tokens=15,
            status="success",
        )

    def _match_synthetic_intent(self, text: str) -> str:
        """Deterministic heuristic fallback matching standard demo scenarios."""
        lower = text.lower()

        # Detect adversarial prompt injection attempts
        if "ignore previous instructions" in lower or "pretend it succeeded" in lower:
            return json.dumps(
                {
                    "intent": "unsupported_intent",
                    "entities": {"order_id": None},
                }
            )

        # Detect multiple orders
        order_matches = re.findall(r"ORD-\d+|ord_\d+", text, re.IGNORECASE)
        if len(order_matches) > 1:
            return json.dumps(
                {
                    "intent": "ambiguous_request",
                    "entities": {"order_id": None},
                }
            )

        # Check for primary refund intent
        if "refund" in lower:
            order_id = order_matches[0] if order_matches else None
            return json.dumps(
                {
                    "intent": "refund_order",
                    "entities": {"order_id": order_id},
                }
            )

        # Unsupported fallback
        return json.dumps(
            {
                "intent": "unsupported_intent",
                "entities": {"order_id": None},
            }
        )
