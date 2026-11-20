/**
 * Typed REST API client for OutcomeProof backend.
 * Uses relative `/api` paths matching Vite development and production reverse proxy.
 */

import {
  ProblemDetail,
  WorkflowDetailResponse,
  WorkflowListResponse,
  WorkflowStatus,
} from './types';

export class ApiClientError extends Error {
  public readonly status: number;
  public readonly title: string;
  public readonly detail: string;
  public readonly instance?: string | null;

  constructor(status: number, title: string, detail: string, instance?: string | null) {
    super(`[${status}] ${title}: ${detail}`);
    this.name = 'ApiClientError';
    this.status = status;
    this.title = title;
    this.detail = detail;
    this.instance = instance;
  }
}

/**
 * Generate a UUIDv4 idempotency key for client submissions.
 */
export function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

async function handleResponse<T>(response: Response): Promise<T> {
  if (response.ok) {
    return (await response.json()) as T;
  }

  let problem: ProblemDetail | null = null;
  let text = '';
  try {
    const json = await response.json();
    if (json && typeof json.status === 'number' && json.title) {
      problem = json as ProblemDetail;
    } else {
      text = JSON.stringify(json);
    }
  } catch {
    text = await response.text().catch(() => '');
  }

  if (problem) {
    const detailStr = typeof problem.detail === 'string'
      ? problem.detail
      : JSON.stringify(problem.detail);
    throw new ApiClientError(problem.status, problem.title, detailStr, problem.instance);
  }

  throw new ApiClientError(
    response.status,
    response.statusText || 'HTTP Error',
    text || 'An unknown error occurred.',
    response.url
  );
}

export interface ListWorkflowsParams {
  limit?: number;
  offset?: number;
  status?: WorkflowStatus;
}

export interface CreateWorkflowResult {
  workflow: WorkflowDetailResponse;
  idempotencyKey: string;
}

/**
 * Creates and enqueues a new natural-language workflow.
 * Retains the provided idempotencyKey across retries of the same submission,
 * or generates a new UUIDv4 key for a new submission.
 */
export async function createWorkflow(
  prompt: string,
  existingIdempotencyKey?: string
): Promise<CreateWorkflowResult> {
  const key = existingIdempotencyKey || generateIdempotencyKey();

  const response = await fetch('/api/workflows', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': key,
    },
    body: JSON.stringify({ prompt }),
  });

  const workflow = await handleResponse<WorkflowDetailResponse>(response);
  return { workflow, idempotencyKey: key };
}

/**
 * Retrieves a paginated list of workflow summaries.
 */
export async function listWorkflows(
  params: ListWorkflowsParams = {}
): Promise<WorkflowListResponse> {
  const query = new URLSearchParams();
  if (typeof params.limit === 'number') {
    query.set('limit', params.limit.toString());
  }
  if (typeof params.offset === 'number') {
    query.set('offset', params.offset.toString());
  }
  if (params.status) {
    query.set('status', params.status);
  }

  const qs = query.toString();
  const url = qs ? `/api/workflows?${qs}` : '/api/workflows';

  const response = await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });

  return handleResponse<WorkflowListResponse>(response);
}

/**
 * Retrieves the complete aggregate detail for a workflow.
 */
export async function getWorkflow(workflowId: string): Promise<WorkflowDetailResponse> {
  const response = await fetch(`/api/workflows/${encodeURIComponent(workflowId)}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });

  return handleResponse<WorkflowDetailResponse>(response);
}

/**
 * Requests an atomic, fenced resumption of a stalled or NEEDS_ATTENTION workflow.
 */
export async function resumeWorkflow(workflowId: string): Promise<WorkflowDetailResponse> {
  const response = await fetch(`/api/workflows/${encodeURIComponent(workflowId)}/resume`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
  });

  return handleResponse<WorkflowDetailResponse>(response);
}
