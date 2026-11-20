"""Intent validation and sanitization engine."""

import json
import re

from app.core.errors import OutcomeProofError
from app.intent.schemas import RawIntentOutput, SupportedIntent, ValidatedIntent


class IntentValidationError(OutcomeProofError):
    """Raised when an extracted intent is invalid, ambiguous, or unsupported."""

    def __init__(self, message: str, code: str = "INTENT_VALIDATION_ERROR"):
        super().__init__(message=message, code=code)


def clean_json_content(raw_text: str) -> str:
    """Strip markdown code fences and extraneous whitespace from LLM output."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"\s*```$", "", text, flags=re.MULTILINE)
    return text.strip()


class IntentValidator:
    """Enforces strict allowlist and schema validation on model outputs."""

    @staticmethod
    def validate(raw_llm_content: str) -> ValidatedIntent:
        """Parses and verifies raw model JSON against the strict intent allowlist."""
        cleaned = clean_json_content(raw_llm_content)
        if not cleaned:
            raise IntentValidationError("Model returned empty intent output.")

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError as e:
            raise IntentValidationError(f"Model output is not valid JSON: {e}") from e

        try:
            raw_output = RawIntentOutput.model_validate(data)
        except Exception as e:
            raise IntentValidationError(f"Model output failed schema validation: {e}") from e

        # Strict allowlist check
        normalized_intent = raw_output.intent.strip().lower()
        if normalized_intent != SupportedIntent.REFUND_ORDER.value:
            raise IntentValidationError(
                f"Unsupported intent '{raw_output.intent}'. "
                f"Supported intents: {[i.value for i in SupportedIntent]}"
            )

        order_id = raw_output.entities.order_id
        if not order_id or not isinstance(order_id, str) or not order_id.strip():
            raise IntentValidationError("Missing required entity: 'order_id' was not provided.")

        clean_order_id = order_id.strip().upper()

        # Check for ambiguous multiple order IDs
        matches = re.findall(r"ORD-?\d+|ORD_?\d+", clean_order_id, re.IGNORECASE)
        if len(matches) > 1:
            raise IntentValidationError(
                f"Ambiguous request: multiple order IDs detected ({matches})."
            )

        return ValidatedIntent(
            intent=SupportedIntent.REFUND_ORDER,
            order_id=clean_order_id,
        )
