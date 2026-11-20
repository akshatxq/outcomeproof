import React from 'react';
import { OperationDetail, VerificationStatus, ExecutionStatus } from '../api';

interface OperationsViewProps {
  operations: OperationDetail[];
}

const EXEC_BADGES: Record<ExecutionStatus, { bg: string; text: string }> = {
  PENDING: { bg: '#f1f5f9', text: '#64748b' },
  IN_PROGRESS: { bg: '#eff6ff', text: '#2563eb' },
  SUCCEEDED: { bg: '#f0fdf4', text: '#16a34a' },
  FAILED: { bg: '#fef2f2', text: '#dc2626' },
  UNKNOWN: { bg: '#fffbeb', text: '#d97706' },
};

const VERIF_BADGES: Record<VerificationStatus, { bg: string; text: string; border: string }> = {
  NOT_CHECKED: { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' },
  VERIFIED: { bg: '#f0fdf4', text: '#16a34a', border: '#86efac' },
  MISMATCH: { bg: '#fef2f2', text: '#dc2626', border: '#fca5a5' },
  UNRESOLVED: { bg: '#fffbeb', text: '#d97706', border: '#fde68a' },
};

export const OperationsView: React.FC<OperationsViewProps> = ({ operations }) => {
  if (operations.length === 0) {
    return (
      <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
        No operations planned for this workflow.
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      {operations.map((op, idx) => {
        const execStyle = EXEC_BADGES[op.execution_status] || { bg: '#f1f5f9', text: '#64748b' };
        const verifStyle = VERIF_BADGES[op.verification_status] || { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' };

        return (
          <div
            key={op.id}
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-md)',
              padding: '20px',
              boxShadow: 'var(--shadow-sm)',
            }}
          >
            {/* Header */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '14px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <span
                  style={{
                    background: '#0f172a',
                    color: '#ffffff',
                    fontSize: '11px',
                    fontWeight: 700,
                    padding: '2px 7px',
                    borderRadius: 'var(--radius-sm)',
                  }}
                >
                  Step {idx + 1}
                </span>
                <span style={{ fontSize: '15px', fontWeight: 600 }}>
                  {op.step_key} ({op.operation_alias})
                </span>
                <span style={{ fontSize: '12px', color: 'var(--text-muted)', fontFamily: 'monospace' }}>
                  type: {op.operation_type}
                </span>
              </div>

              <div style={{ display: 'flex', gap: '8px' }}>
                <span
                  style={{
                    padding: '3px 8px',
                    borderRadius: 'var(--radius-sm)',
                    fontSize: '11px',
                    fontWeight: 600,
                    background: execStyle.bg,
                    color: execStyle.text,
                  }}
                >
                  Exec: {op.execution_status}
                </span>
                <span
                  style={{
                    padding: '3px 8px',
                    borderRadius: 'var(--radius-sm)',
                    fontSize: '11px',
                    fontWeight: 600,
                    background: verifStyle.bg,
                    color: verifStyle.text,
                    border: `1px solid ${verifStyle.border}`,
                  }}
                >
                  Verif: {op.verification_status}
                </span>
              </div>
            </div>

            {/* Arguments and Expectations */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px', marginBottom: '16px' }}>
              <div style={{ background: '#f8fafc', padding: '10px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid #f1f5f9' }}>
                <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: '4px' }}>
                  INPUT ARGUMENTS
                </div>
                <pre style={{ fontSize: '12px', fontFamily: 'monospace', color: 'var(--text-secondary)', margin: 0, overflowX: 'auto' }}>
                  {JSON.stringify(op.arguments, null, 2)}
                </pre>
              </div>

              <div style={{ background: '#f8fafc', padding: '10px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid #f1f5f9' }}>
                <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: '4px' }}>
                  EXPECTED POSTCONDITION
                </div>
                <pre style={{ fontSize: '12px', fontFamily: 'monospace', color: 'var(--text-secondary)', margin: 0, overflowX: 'auto' }}>
                  {JSON.stringify(op.expected_postcondition, null, 2)}
                </pre>
              </div>
            </div>

            {/* Attempts */}
            <div style={{ marginBottom: '14px' }}>
              <div style={{ fontSize: '12px', fontWeight: 600, color: 'var(--text-secondary)', marginBottom: '6px' }}>
                Execution Attempts ({op.attempts.length})
              </div>
              {op.attempts.length === 0 ? (
                <div style={{ fontSize: '12px', color: 'var(--text-muted)', fontStyle: 'italic' }}>
                  No execution attempts recorded yet.
                </div>
              ) : (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '12px' }}>
                    <thead>
                      <tr style={{ background: '#f1f5f9', textAlign: 'left', color: 'var(--text-muted)' }}>
                        <th style={{ padding: '6px 10px' }}>#</th>
                        <th style={{ padding: '6px 10px' }}>HTTP Status</th>
                        <th style={{ padding: '6px 10px' }}>Outcome</th>
                        <th style={{ padding: '6px 10px' }}>Started At</th>
                        <th style={{ padding: '6px 10px' }}>Error Details</th>
                      </tr>
                    </thead>
                    <tbody>
                      {op.attempts.map((att) => (
                        <tr key={att.attempt_no} style={{ borderBottom: '1px solid #f1f5f9' }}>
                          <td style={{ padding: '6px 10px', fontWeight: 600 }}>{att.attempt_no}</td>
                          <td style={{ padding: '6px 10px' }}>
                            <span style={{ fontWeight: 600, color: att.response_status && att.response_status < 400 ? 'var(--color-success)' : 'var(--color-danger)' }}>
                              {att.response_status ?? '—'}
                            </span>
                          </td>
                          <td style={{ padding: '6px 10px', color: 'var(--text-secondary)' }}>{att.outcome}</td>
                          <td style={{ padding: '6px 10px', color: 'var(--text-muted)' }}>
                            {new Date(att.started_at).toLocaleTimeString()}
                          </td>
                          <td style={{ padding: '6px 10px', color: 'var(--color-danger)', maxWidth: '300px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {att.error_message || 'None'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Verification Evidence */}
            <div>
              <div style={{ fontSize: '12px', fontWeight: 600, color: 'var(--text-secondary)', marginBottom: '6px' }}>
                Independent Readback Evidence ({op.verification_results.length})
              </div>
              {op.verification_results.length === 0 ? (
                <div style={{ fontSize: '12px', color: 'var(--text-muted)', fontStyle: 'italic' }}>
                  No independent readback checks executed yet.
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                  {op.verification_results.map((ver, vIdx) => {
                    const vStyle = VERIF_BADGES[ver.status] || { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' };
                    return (
                      <div
                        key={vIdx}
                        style={{
                          background: '#f8fafc',
                          border: `1px solid ${vStyle.border}`,
                          borderRadius: 'var(--radius-sm)',
                          padding: '10px 12px',
                          fontSize: '12px',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                            <span style={{ fontWeight: 600 }}>{ver.check_name}</span>
                            {ver.is_final_sweep && (
                              <span style={{ fontSize: '10px', background: '#dbeafe', color: '#1e40af', padding: '1px 5px', borderRadius: '3px', fontWeight: 600 }}>
                                Final Sweep
                              </span>
                            )}
                          </div>
                          <span style={{ padding: '2px 6px', borderRadius: '3px', fontWeight: 700, fontSize: '10px', background: vStyle.bg, color: vStyle.text, border: `1px solid ${vStyle.border}` }}>
                            {ver.status}
                          </span>
                        </div>
                        <div style={{ color: 'var(--text-muted)', fontSize: '11px', marginBottom: '4px' }}>
                          Evidence URL: <code>{ver.evidence_reference}</code>
                        </div>
                        <div style={{ fontSize: '11px', color: 'var(--text-secondary)' }}>
                          Observed State: <code>{JSON.stringify(ver.observed_state)}</code>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
};
