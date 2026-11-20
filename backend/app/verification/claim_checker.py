"""Pure deterministic claim checker mapping agent claims against independent evidence."""

from typing import Optional

from app.db.models.enums import ClaimCheckerResult, VerificationStatus


def evaluate_claim(
    claimed_status: Optional[str],
    verification_status: Optional[VerificationStatus],
    is_alias_known: bool = True,
) -> ClaimCheckerResult:
    """Deterministic matrix comparison between claimed status and verification evidence.

    Invariants:
    - Missing claims or unknown aliases return FLAGGED.
    - Free-text reasons are completely ignored.
    - Pure function with zero external side effects.
    """
    if not is_alias_known or claimed_status is None:
        return ClaimCheckerResult.FLAGGED

    normalized_claim = claimed_status.strip().lower()

    if normalized_claim not in ("completed", "failed", "succeeded"):
        return ClaimCheckerResult.FLAGGED

    if verification_status is None:
        verification_status = VerificationStatus.NOT_CHECKED

    if normalized_claim in ("completed", "succeeded"):
        if verification_status == VerificationStatus.VERIFIED:
            return ClaimCheckerResult.SUPPORTED
        elif verification_status == VerificationStatus.MISMATCH:
            return ClaimCheckerResult.CONTRADICTED
        elif verification_status in (VerificationStatus.UNRESOLVED, VerificationStatus.NOT_CHECKED):
            return ClaimCheckerResult.UNSUPPORTED

    elif normalized_claim == "failed":
        if verification_status == VerificationStatus.VERIFIED:
            return ClaimCheckerResult.CONTRADICTED
        else:
            return ClaimCheckerResult.SUPPORTED

    return ClaimCheckerResult.FLAGGED
