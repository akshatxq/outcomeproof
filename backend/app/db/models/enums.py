"""Database Enums for Workflow, Execution, and Verification statuses."""

import enum


class WorkflowStatus(str, enum.Enum):
    """Lifecycle status of the entire workflow."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    NEEDS_ATTENTION = "NEEDS_ATTENTION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ExecutionStatus(str, enum.Enum):
    """Low-level API execution outcome for a specific operation."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class VerificationStatus(str, enum.Enum):
    """Independent readback verification outcome."""

    NOT_CHECKED = "NOT_CHECKED"
    VERIFIED = "VERIFIED"
    MISMATCH = "MISMATCH"
    UNRESOLVED = "UNRESOLVED"


class ClaimCheckerResult(str, enum.Enum):
    """Result of deterministic comparison between agent claim and verification evidence."""

    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    NOT_ASSESSED = "NOT_ASSESSED"
    FLAGGED = "FLAGGED"
