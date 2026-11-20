import React from 'react';
import { WorkflowSummaryResponse, WorkflowStatus } from '../api';

interface WorkflowListProps {
  workflows: WorkflowSummaryResponse[];
  total: number;
  loading: boolean;
  error: string | null;
  statusFilter?: WorkflowStatus;
  onStatusFilterChange: (status?: WorkflowStatus) => void;
  offset: number;
  limit: number;
  onPageChange: (newOffset: number) => void;
  onSelectWorkflow: (id: string) => void;
  onRefresh: () => void;
}

const STATUS_COLORS: Record<WorkflowStatus, { bg: string; text: string; border: string }> = {
  QUEUED: { bg: '#f1f5f9', text: '#475569', border: '#cbd5e1' },
  RUNNING: { bg: '#eff6ff', text: '#2563eb', border: '#bfdbfe' },
  PAUSED: { bg: '#fefce8', text: '#ca8a04', border: '#fef08a' },
  NEEDS_ATTENTION: { bg: '#fffbeb', text: '#d97706', border: '#fde68a' },
  COMPLETED: { bg: '#f0fdf4', text: '#16a34a', border: '#bbf7d0' },
  FAILED: { bg: '#fef2f2', text: '#dc2626', border: '#fecaca' },
};

export const WorkflowList: React.FC<WorkflowListProps> = ({
  workflows,
  total,
  loading,
  error,
  statusFilter,
  onStatusFilterChange,
  offset,
  limit,
  onPageChange,
  onSelectWorkflow,
  onRefresh,
}) => {
  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-color)',
        borderRadius: 'var(--radius-lg)',
        boxShadow: 'var(--shadow-sm)',
        overflow: 'hidden',
      }}
    >
      {/* Control Header */}
      <div
        style={{
          padding: '16px 24px',
          borderBottom: '1px solid var(--border-color)',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '12px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <h2 style={{ fontSize: '16px', fontWeight: 600 }}>Workflows ({total})</h2>
          <button
            onClick={onRefresh}
            disabled={loading}
            style={{
              padding: '4px 10px',
              fontSize: '12px',
              background: '#f8fafc',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-sm)',
              color: 'var(--text-secondary)',
            }}
          >
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <label htmlFor="status-select" style={{ fontSize: '13px', color: 'var(--text-secondary)' }}>
            Status:
          </label>
          <select
            id="status-select"
            value={statusFilter || ''}
            onChange={(e) => onStatusFilterChange((e.target.value as WorkflowStatus) || undefined)}
            style={{
              padding: '6px 10px',
              fontSize: '13px',
              fontFamily: 'inherit',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-md)',
              background: 'var(--bg-surface)',
              outline: 'none',
            }}
          >
            <option value="">All Statuses</option>
            <option value="QUEUED">QUEUED</option>
            <option value="RUNNING">RUNNING</option>
            <option value="PAUSED">PAUSED</option>
            <option value="NEEDS_ATTENTION">NEEDS_ATTENTION</option>
            <option value="COMPLETED">COMPLETED</option>
            <option value="FAILED">FAILED</option>
          </select>
        </div>
      </div>

      {/* Error state */}
      {error && (
        <div
          style={{
            padding: '16px 24px',
            background: '#fef2f2',
            color: 'var(--color-danger)',
            fontSize: '14px',
            borderBottom: '1px solid #fecaca',
          }}
        >
          {error}
        </div>
      )}

      {/* Table */}
      <div style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left' }}>
          <thead>
            <tr style={{ background: '#f8fafc', borderBottom: '1px solid var(--border-color)' }}>
              <th style={{ padding: '12px 24px', fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)' }}>
                TASK INSTRUCTION
              </th>
              <th style={{ padding: '12px 16px', fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)' }}>
                INTENT
              </th>
              <th style={{ padding: '12px 16px', fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)' }}>
                STATUS
              </th>
              <th style={{ padding: '12px 16px', fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)' }}>
                CREATED
              </th>
              <th style={{ padding: '12px 24px', fontSize: '12px', fontWeight: 600, color: 'var(--text-muted)', textAlign: 'right' }}>
                ACTION
              </th>
            </tr>
          </thead>
          <tbody>
            {loading && workflows.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ padding: '36px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
                  Loading workflows...
                </td>
              </tr>
            ) : workflows.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ padding: '36px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
                  No workflows found. Submit a task above to execute and verify.
                </td>
              </tr>
            ) : (
              workflows.map((wf) => {
                const sColor = STATUS_COLORS[wf.workflow_status] || {
                  bg: '#f1f5f9',
                  text: '#475569',
                  border: '#cbd5e1',
                };
                return (
                  <tr
                    key={wf.id}
                    onClick={() => onSelectWorkflow(wf.id)}
                    style={{
                      borderBottom: '1px solid var(--border-color)',
                      cursor: 'pointer',
                      transition: 'background-color 0.1s',
                    }}
                    onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = '#f8fafc')}
                    onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = 'transparent')}
                  >
                    <td style={{ padding: '14px 24px', fontSize: '14px', maxWidth: '380px' }}>
                      <div style={{ fontWeight: 500, color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {wf.user_task}
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)', marginTop: '2px', fontFamily: 'monospace' }}>
                        {wf.id}
                      </div>
                    </td>
                    <td style={{ padding: '14px 16px', fontSize: '13px', color: 'var(--text-secondary)' }}>
                      {wf.intent || '—'}
                    </td>
                    <td style={{ padding: '14px 16px' }}>
                      <span
                        style={{
                          display: 'inline-block',
                          padding: '3px 8px',
                          borderRadius: 'var(--radius-sm)',
                          fontSize: '11px',
                          fontWeight: 600,
                          backgroundColor: sColor.bg,
                          color: sColor.text,
                          border: `1px solid ${sColor.border}`,
                        }}
                      >
                        {wf.workflow_status}
                      </span>
                    </td>
                    <td style={{ padding: '14px 16px', fontSize: '13px', color: 'var(--text-secondary)' }}>
                      {new Date(wf.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                    </td>
                    <td style={{ padding: '14px 24px', textAlign: 'right' }}>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectWorkflow(wf.id);
                        }}
                        style={{
                          padding: '5px 12px',
                          fontSize: '12px',
                          fontWeight: 500,
                          borderRadius: 'var(--radius-sm)',
                          border: '1px solid var(--border-color)',
                          background: '#ffffff',
                          color: 'var(--color-brand)',
                        }}
                      >
                        View Details →
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination Footer */}
      <div
        style={{
          padding: '12px 24px',
          borderTop: '1px solid var(--border-color)',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          fontSize: '13px',
          color: 'var(--text-secondary)',
          background: '#f8fafc',
        }}
      >
        <span>
          Page {currentPage} of {totalPages} ({total} total)
        </span>
        <div style={{ display: 'flex', gap: '8px' }}>
          <button
            onClick={() => onPageChange(Math.max(0, offset - limit))}
            disabled={offset === 0 || loading}
            style={{
              padding: '4px 12px',
              fontSize: '12px',
              background: '#ffffff',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-sm)',
              cursor: offset === 0 ? 'not-allowed' : 'pointer',
              opacity: offset === 0 ? 0.5 : 1,
            }}
          >
            Previous
          </button>
          <button
            onClick={() => onPageChange(offset + limit)}
            disabled={offset + limit >= total || loading}
            style={{
              padding: '4px 12px',
              fontSize: '12px',
              background: '#ffffff',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-sm)',
              cursor: offset + limit >= total ? 'not-allowed' : 'pointer',
              opacity: offset + limit >= total ? 0.5 : 1,
            }}
          >
            Next
          </button>
        </div>
      </div>
    </div>
  );
};
