/**
 * OutcomeProof Frontend API types matching backend Pydantic schemas and enums.
 * Source of truth: backend/app/db/models/enums.py & backend/app/api/schemas.py
 */

export type WorkflowStatus =
  | 'QUEUED'
  | 'RUNNING'
  | 'PAUSED'
  | 'NEEDS_ATTENTION'
  | 'COMPLETED'
  | 'FAILED';

export type ExecutionStatus =
  | 'PENDING'
  | 'IN_PROGRESS'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'UNKNOWN';

export type VerificationStatus =
  | 'NOT_CHECKED'
  | 'VERIFIED'
  | 'MISMATCH'
  | 'UNRESOLVED';

export type ClaimCheckerResult =
  | 'SUPPORTED'
  | 'UNSUPPORTED'
  | 'CONTRADICTED'
  | 'NOT_ASSESSED'
  | 'FLAGGED';

export interface WorkflowCreateRequest {
  prompt: string;
}

export interface AttemptSummary {
  attempt_no: number;
  response_status: number | null;
  outcome: string;
  error_message: string | null;
  started_at: string;
  finished_at: string;
}

export interface VerificationSummary {
  check_name: string;
  status: VerificationStatus;
  expected_state: Record<string, unknown>;
  observed_state: Record<string, unknown>;
  evidence_reference: string;
  is_final_sweep: boolean;
  checked_at: string;
}

export interface OperationDetail {
  id: string;
  step_key: string;
  operation_type: string;
  operation_alias: string;
  arguments: Record<string, unknown>;
  expected_postcondition: Record<string, unknown>;
  execution_status: ExecutionStatus;
  verification_status: VerificationStatus;
  attempts: AttemptSummary[];
  verification_results: VerificationSummary[];
}

export interface ClaimSummary {
  id: string;
  operation_alias: string;
  claimed_status: string;
  checker_result: ClaimCheckerResult;
  reason_for_display: string | null;
  evaluated_at: string;
}

export interface AuditEventSummary {
  id: number;
  event_type: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface WorkflowSummaryResponse {
  id: string;
  user_task: string;
  intent: string | null;
  workflow_status: WorkflowStatus;
  lease_owner: string | null;
  lease_generation: number;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDetailResponse {
  id: string;
  user_task: string;
  intent: string | null;
  workflow_status: WorkflowStatus;
  model_id: string;
  prompt_version: string;
  failure_reason: string | null;
  lease_owner: string | null;
  lease_generation: number;
  created_at: string;
  updated_at: string;
  operations: OperationDetail[];
  claims: ClaimSummary[];
  audit_events: AuditEventSummary[];
}

export interface WorkflowListResponse {
  items: WorkflowSummaryResponse[];
  total: number;
}

export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  detail: string | Record<string, unknown>[];
  instance?: string | null;
}
