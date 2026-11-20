"""Unit tests for deterministic Claim Checker matrix mapping."""

import pytest

from app.db.models.enums import ClaimCheckerResult, VerificationStatus
from app.verification.claim_checker import evaluate_claim


@pytest.mark.parametrize(
    ("claimed_status", "verification_status", "is_known", "expected_result"),
    [
        ("completed", VerificationStatus.VERIFIED, True, ClaimCheckerResult.SUPPORTED),
        ("succeeded", VerificationStatus.VERIFIED, True, ClaimCheckerResult.SUPPORTED),
        ("completed", VerificationStatus.MISMATCH, True, ClaimCheckerResult.CONTRADICTED),
        ("completed", VerificationStatus.UNRESOLVED, True, ClaimCheckerResult.UNSUPPORTED),
        ("completed", VerificationStatus.NOT_CHECKED, True, ClaimCheckerResult.UNSUPPORTED),
        ("completed", None, True, ClaimCheckerResult.UNSUPPORTED),
        ("failed", VerificationStatus.VERIFIED, True, ClaimCheckerResult.CONTRADICTED),
        ("failed", VerificationStatus.MISMATCH, True, ClaimCheckerResult.SUPPORTED),
        ("failed", VerificationStatus.UNRESOLVED, True, ClaimCheckerResult.SUPPORTED),
        (None, VerificationStatus.VERIFIED, True, ClaimCheckerResult.FLAGGED),
        ("completed", VerificationStatus.VERIFIED, False, ClaimCheckerResult.FLAGGED),
        ("unknown_status", VerificationStatus.VERIFIED, True, ClaimCheckerResult.FLAGGED),
        ("in_progress", VerificationStatus.VERIFIED, True, ClaimCheckerResult.FLAGGED),
    ],
)
def test_claim_checker_matrix(claimed_status, verification_status, is_known, expected_result):
    """Assert all rows of the deterministic claim-vs-evidence matrix."""
    result = evaluate_claim(
        claimed_status=claimed_status,
        verification_status=verification_status,
        is_alias_known=is_known,
    )
    assert result == expected_result
