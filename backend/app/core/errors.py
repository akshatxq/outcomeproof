"""OutcomeProof core domain error definitions."""


class OutcomeProofError(Exception):
    """Base exception for all OutcomeProof errors."""

    def __init__(self, message: str, code: str = "INTERNAL_ERROR"):
        super().__init__(message)
        self.message = message
        self.code = code


class IdempotencyConflictError(OutcomeProofError):
    """Raised when an idempotency key is reused with mismatched parameters."""

    def __init__(self, message: str = "Idempotency key reused with different payload parameters."):
        super().__init__(message=message, code="IDEMPOTENCY_CONFLICT")


class PreExistingRefundError(OutcomeProofError):
    """Raised when an existing refund is detected before workflow execution."""

    def __init__(
        self, message: str = "A refund already exists on this payment prior to workflow execution."
    ):
        super().__init__(message=message, code="PRE_EXISTING_REFUND")


class IneligibleRefundError(OutcomeProofError):
    """Raised when a payment is not eligible for refund (e.g. over-refund or currency mismatch)."""

    def __init__(self, message: str, code: str = "INELIGIBLE_REFUND"):
        super().__init__(message=message, code=code)


class VerificationMismatchError(OutcomeProofError):
    """Raised when independent readback contradicts execution report."""

    def __init__(
        self, message: str = "Independent readback verification contradicted execution claim."
    ):
        super().__init__(message=message, code="VERIFICATION_MISMATCH")


class SimulatedCrash(BaseException):
    """Special crash exception that bypasses normal Exception handling in tests."""

    pass
