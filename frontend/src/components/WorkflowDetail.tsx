import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  getWorkflow,
  resumeWorkflow,
  useSSE,
  WorkflowDetailResponse,
  ApiClientError,
  WorkflowStatus,
  AuditEventSummary,
  SSEConnectionStatus,
} from '../api';
import { OperationsView } from './OperationsView';
import { ClaimsVsEvidence } from './ClaimsVsEvidence';
import { EventTimeline } from './EventTimeline';

interface WorkflowDetailProps {
  workflowId: string;
  onBack: () => void;
}

type TabType = 'operations' | 'claims' | 'audit';

const STATUS_COLORS: Record<WorkflowStatus, { bg: string; text: string; border: string }> = {
  QUEUED: { bg: '#f1f5f9', text: '#475569', border: '#cbd5e1' },
  RUNNING: { bg: '#eff6ff', text: '#2563eb', border: '#bfdbfe' },
  PAUSED: { bg: '#fefce8', text: '#ca8a04', border: '#fef08a' },
  NEEDS_ATTENTION: { bg: '#fffbeb', text: '#d97706', border: '#fde68a' },
  COMPLETED: { bg: '#f0fdf4', text: '#16a34a', border: '#bbf7d0' },
  FAILED: { bg: '#fef2f2', text: '#dc2626', border: '#fecaca' },
};

const SSE_INDICATORS: Record<SSEConnectionStatus, { color: string; label: string }> = {
  idle: { color: '#94a3b8', label: 'Idle' },
  connecting: { color: '#d97706', label: 'Connecting' },
  connected: { color: '#16a34a', label: 'Live SSE' },
  error: { color: '#d97706', label: 'Reconnecting' },
  closed: { color: '#94a3b8', label: 'Disconnected' },
};

const getProviderBadge = (modelId: string) => {
  const normalized = (modelId || '').toLowerCase().trim();
  if (normalized === 'google' || normalized.includes('gemini')) {
    const detail =
      normalized.includes('gemini') && normalized !== 'gemini'
        ? `LIVE · Gemini (${modelId})`
        : 'LIVE · Gemini';
    return {
      label: detail,
      bg: '#eff6ff',
      text: '#1d4ed8',
      border: '#bfdbfe',
      dot: '#2563eb',
    };
  }
  if (normalized === 'replay') {
    return {
      label: 'REPLAY · Deterministic',
      bg: '#f8fafc',
      text: '#475569',
      border: '#cbd5e1',
      dot: '#64748b',
    };
  }
  return {
    label: modelId ? `MODEL · ${modelId}` : 'UNKNOWN MODEL',
    bg: '#f8fafc',
    text: '#475569',
    border: '#cbd5e1',
    dot: '#64748b',
  };
};

export const WorkflowDetail: React.FC<WorkflowDetailProps> = ({ workflowId, onBack }) => {
  const [workflow, setWorkflow] = useState<WorkflowDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TabType>('operations');
  const [resuming, setResuming] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // 1. Live SSE Hook integration
  const { events: sseEvents, status: sseStatus, isTerminal } = useSSE(workflowId);
  const debounceTimerRef = useRef<number | null>(null);

  // 2. Fetch authoritative state via REST
  const fetchDetail = useCallback(async (isSilent = false) => {
    if (!isSilent) setLoading(true);
    setError(null);
    try {
      const data = await getWorkflow(workflowId);
      setWorkflow(data);
    } catch (err) {
      if (!isSilent) {
        if (err instanceof ApiClientError) {
          setError(`[${err.status}] ${err.detail}`);
        } else {
          setError('Failed to fetch workflow detail.');
        }
      }
    } finally {
      if (!isSilent) setLoading(false);
    }
  }, [workflowId]);

  // Initial fetch on mount or ID change
  useEffect(() => {
    fetchDetail();
  }, [fetchDetail]);

  // 3. Debounced REST refresh on arrival of domain events
  useEffect(() => {
    if (sseEvents.length === 0) return;

    if (debounceTimerRef.current) {
      window.clearTimeout(debounceTimerRef.current);
    }

    debounceTimerRef.current = window.setTimeout(() => {
      fetchDetail(true);
    }, 300);

    return () => {
      if (debounceTimerRef.current) {
        window.clearTimeout(debounceTimerRef.current);
      }
    };
  }, [sseEvents.length, fetchDetail]);

  // 4. Terminal event handling: trigger final authoritative refresh
  useEffect(() => {
    if (isTerminal) {
      fetchDetail(true);
    }
  }, [isTerminal, fetchDetail]);

  // 5. Merge initial audit events with streaming SSE events without duplicate IDs
  const mergedAuditEvents = useMemo(() => {
    const eventMap = new Map<number, AuditEventSummary>();
    if (workflow?.audit_events) {
      workflow.audit_events.forEach((ev) => eventMap.set(ev.id, ev));
    }
    sseEvents.forEach((ev) => eventMap.set(ev.id, ev));
    return Array.from(eventMap.values()).sort((a, b) => a.id - b.id);
  }, [workflow?.audit_events, sseEvents]);

  const handleResume = async () => {
    if (!workflow) return;
    setResuming(true);
    setActionError(null);
    try {
      const updated = await resumeWorkflow(workflow.id);
      setWorkflow(updated);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setActionError(`Resume failed: [${err.status}] ${err.detail}`);
      } else {
        setActionError('Failed to resume workflow.');
      }
    } finally {
      setResuming(false);
    }
  };

  if (loading && !workflow) {
    return (
      <div style={{ padding: '48px', textAlign: 'center', color: 'var(--text-secondary)' }}>
        Loading workflow detail...
      </div>
    );
  }

  if (error || !workflow) {
    return (
      <div style={{ padding: '24px', background: '#fef2f2', border: '1px solid #fecaca', borderRadius: 'var(--radius-md)', color: 'var(--color-danger)' }}>
        <p style={{ fontWeight: 600, marginBottom: '8px' }}>Failed to load workflow</p>
        <p style={{ fontSize: '13px', marginBottom: '16px' }}>{error || 'Workflow not found.'}</p>
        <button
          onClick={onBack}
          style={{ padding: '6px 12px', background: '#ffffff', border: '1px solid #fecaca', borderRadius: 'var(--radius-sm)' }}
        >
          ← Back to Dashboard
        </button>
      </div>
    );
  }

  const sColor = STATUS_COLORS[workflow.workflow_status] || { bg: '#f1f5f9', text: '#475569', border: '#cbd5e1' };
  const modelBadge = getProviderBadge(workflow.model_id);
  const canResume = workflow.workflow_status === 'NEEDS_ATTENTION';
  const isWorkflowTerminal =
    isTerminal || workflow.workflow_status === 'COMPLETED' || workflow.workflow_status === 'FAILED';
  const sseInd =
    sseStatus === 'closed' && isWorkflowTerminal
      ? { color: '#94a3b8', label: 'Stream ended' }
      : SSE_INDICATORS[sseStatus] || SSE_INDICATORS.idle;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
      {/* Header bar */}
      <div
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-color)',
          borderRadius: 'var(--radius-lg)',
          padding: '20px 24px',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '12px' }}>
          <div>
            <button
              onClick={onBack}
              style={{
                background: 'none',
                border: 'none',
                color: 'var(--color-brand)',
                fontSize: '13px',
                fontWeight: 600,
                padding: 0,
                marginBottom: '8px',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '4px',
                cursor: 'pointer',
              }}
            >
              ← Back to Workflows
            </button>
            <h1 style={{ fontSize: '18px', fontWeight: 700, color: 'var(--text-primary)' }}>
              {workflow.user_task}
            </h1>
            <div style={{ fontSize: '12px', color: 'var(--text-muted)', fontFamily: 'monospace', marginTop: '4px' }}>
              ID: {workflow.id} &bull; Intent: {workflow.intent || '—'} &bull; Provider: {workflow.model_id} &bull; Lease Gen: {workflow.lease_generation}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            {/* LLM Provider / Model Badge */}
            <div
              data-testid="provider-model-badge"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                fontSize: '12px',
                fontWeight: 600,
                padding: '4px 10px',
                borderRadius: 'var(--radius-sm)',
                backgroundColor: modelBadge.bg,
                color: modelBadge.text,
                border: `1px solid ${modelBadge.border}`,
              }}
            >
              <span
                style={{
                  width: '6px',
                  height: '6px',
                  borderRadius: '50%',
                  backgroundColor: modelBadge.dot,
                }}
              />
              <span>{modelBadge.label}</span>
            </div>

            {/* SSE Connection Pill */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                fontSize: '12px',
                padding: '3px 8px',
                borderRadius: 'var(--radius-sm)',
                background: '#f8fafc',
                border: '1px solid var(--border-color)',
                color: 'var(--text-secondary)',
              }}
            >
              <span
                style={{
                  width: '7px',
                  height: '7px',
                  borderRadius: '50%',
                  backgroundColor: sseInd.color,
                }}
              />
              <span>{sseInd.label}</span>
            </div>

            {/* Workflow Status Badge */}
            <span
              style={{
                display: 'inline-block',
                padding: '4px 10px',
                borderRadius: 'var(--radius-sm)',
                fontSize: '12px',
                fontWeight: 700,
                backgroundColor: sColor.bg,
                color: sColor.text,
                border: `1px solid ${sColor.border}`,
              }}
            >
              {workflow.workflow_status}
            </span>

            {canResume && (
              <button
                onClick={handleResume}
                disabled={resuming}
                style={{
                  padding: '6px 14px',
                  background: 'var(--color-warning)',
                  color: '#ffffff',
                  border: 'none',
                  borderRadius: 'var(--radius-md)',
                  fontSize: '12px',
                  fontWeight: 600,
                  cursor: 'pointer',
                }}
              >
                {resuming ? 'Resuming...' : 'Resume Workflow'}
              </button>
            )}

            <button
              onClick={() => fetchDetail(false)}
              disabled={loading}
              style={{
                padding: '6px 12px',
                background: '#ffffff',
                border: '1px solid var(--border-color)',
                borderRadius: 'var(--radius-md)',
                fontSize: '12px',
                color: 'var(--text-secondary)',
                cursor: 'pointer',
              }}
            >
              Refresh
            </button>
          </div>
        </div>

        {/* Failure reason banner if present */}
        {workflow.failure_reason && (
          <div
            style={{
              padding: '10px 14px',
              background: '#fef2f2',
              border: '1px solid #fecaca',
              borderRadius: 'var(--radius-md)',
              color: 'var(--color-danger)',
              fontSize: '13px',
              marginTop: '12px',
            }}
          >
            <strong>Failure Reason:</strong> {workflow.failure_reason}
          </div>
        )}

        {actionError && (
          <div
            style={{
              padding: '10px 14px',
              background: '#fef2f2',
              border: '1px solid #fecaca',
              borderRadius: 'var(--radius-md)',
              color: 'var(--color-danger)',
              fontSize: '13px',
              marginTop: '12px',
            }}
          >
            {actionError}
          </div>
        )}
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: '8px', borderBottom: '1px solid var(--border-color)', paddingBottom: '2px' }}>
        <button
          onClick={() => setActiveTab('operations')}
          style={{
            padding: '8px 16px',
            fontSize: '13px',
            fontWeight: 600,
            background: 'none',
            border: 'none',
            borderBottom: activeTab === 'operations' ? '2px solid var(--color-brand)' : '2px solid transparent',
            color: activeTab === 'operations' ? 'var(--color-brand)' : 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          Operations & Verification ({workflow.operations.length})
        </button>

        <button
          onClick={() => setActiveTab('claims')}
          style={{
            padding: '8px 16px',
            fontSize: '13px',
            fontWeight: 600,
            background: 'none',
            border: 'none',
            borderBottom: activeTab === 'claims' ? '2px solid var(--color-brand)' : '2px solid transparent',
            color: activeTab === 'claims' ? 'var(--color-brand)' : 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          Claims vs Independent Evidence ({workflow.claims.length})
        </button>

        <button
          onClick={() => setActiveTab('audit')}
          style={{
            padding: '8px 16px',
            fontSize: '13px',
            fontWeight: 600,
            background: 'none',
            border: 'none',
            borderBottom: activeTab === 'audit' ? '2px solid var(--color-brand)' : '2px solid transparent',
            color: activeTab === 'audit' ? 'var(--color-brand)' : 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          Audit Ledger ({mergedAuditEvents.length})
        </button>
      </div>

      {/* Tab Panels */}
      {activeTab === 'operations' && <OperationsView operations={workflow.operations} />}
      {activeTab === 'claims' && <ClaimsVsEvidence claims={workflow.claims} operations={workflow.operations} />}
      {activeTab === 'audit' && <EventTimeline auditEvents={mergedAuditEvents} />}
    </div>
  );
};
