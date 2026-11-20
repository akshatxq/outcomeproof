import React from 'react';
import { ClaimSummary, OperationDetail, ClaimCheckerResult, VerificationStatus } from '../api';

interface ClaimsVsEvidenceProps {
  claims: ClaimSummary[];
  operations: OperationDetail[];
}

const CHECKER_BADGES: Record<ClaimCheckerResult, { bg: string; text: string; border: string }> = {
  SUPPORTED: { bg: '#f0fdf4', text: '#16a34a', border: '#86efac' },
  CONTRADICTED: { bg: '#fef2f2', text: '#dc2626', border: '#fca5a5' },
  UNSUPPORTED: { bg: '#fffbeb', text: '#d97706', border: '#fde68a' },
  NOT_ASSESSED: { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' },
  FLAGGED: { bg: '#faf5ff', text: '#9333ea', border: '#d8b4fe' },
};

const VERIF_BADGES: Record<VerificationStatus, { bg: string; text: string; border: string }> = {
  NOT_CHECKED: { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' },
  VERIFIED: { bg: '#f0fdf4', text: '#16a34a', border: '#86efac' },
  MISMATCH: { bg: '#fef2f2', text: '#dc2626', border: '#fca5a5' },
  UNRESOLVED: { bg: '#fffbeb', text: '#d97706', border: '#fde68a' },
};

export const ClaimsVsEvidence: React.FC<ClaimsVsEvidenceProps> = ({ claims, operations }) => {
  const opMap = new Map<string, OperationDetail>();
  operations.forEach((op) => opMap.set(op.operation_alias, op));

  if (claims.length === 0) {
    return (
      <div
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border-color)',
          borderRadius: 'var(--radius-md)',
          padding: '32px',
          textAlign: 'center',
          color: 'var(--text-muted)',
          fontSize: '14px',
        }}
      >
        No agent claims recorded. Claims are compiled by the reporting model after step execution and evaluated deterministically against independent evidence.
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <div style={{ fontSize: '13px', color: 'var(--text-secondary)' }}>
        Deterministic Claim Reconciliation: The reporting agent sees execution observations only. The independent verifier reads authoritative external state. The checker compares them deterministically.
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
        {claims.map((claim) => {
          const matchedOp = opMap.get(claim.operation_alias);
          const chkStyle = CHECKER_BADGES[claim.checker_result] || { bg: '#f8fafc', text: '#64748b', border: '#cbd5e1' };
          const latestVerif = matchedOp?.verification_results?.[matchedOp.verification_results.length - 1];
          const verifStatus = latestVerif?.status || matchedOp?.verification_status || 'NOT_CHECKED';
          const verStyle = VERIF_BADGES[verifStatus];

          return (
            <div
              key={claim.id}
              style={{
                background: 'var(--bg-surface)',
                border: '1px solid var(--border-color)',
                borderRadius: 'var(--radius-md)',
                boxShadow: 'var(--shadow-sm)',
                overflow: 'hidden',
              }}
            >
              {/* Header row */}
              <div
                style={{
                  background: '#f8fafc',
                  padding: '10px 16px',
                  borderBottom: '1px solid var(--border-color)',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ fontSize: '13px', fontWeight: 600 }}>Operation: {claim.operation_alias}</span>
                  {matchedOp && (
                    <span style={{ fontSize: '12px', color: 'var(--text-muted)' }}>({matchedOp.step_key})</span>
                  )}
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>Checker Verdict:</span>
                  <span
                    style={{
                      padding: '3px 8px',
                      borderRadius: 'var(--radius-sm)',
                      fontSize: '11px',
                      fontWeight: 700,
                      background: chkStyle.bg,
                      color: chkStyle.text,
                      border: `1px solid ${chkStyle.border}`,
                    }}
                  >
                    {claim.checker_result}
                  </span>
                </div>
              </div>

              {/* Side-by-Side Comparison */}
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0', borderBottom: '1px solid var(--border-color)' }}>
                {/* Left: Agent Claim */}
                <div style={{ padding: '16px', borderRight: '1px solid var(--border-color)' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--text-muted)', letterSpacing: '0.04em' }}>
                      AGENT CLAIM (UNVERIFIED)
                    </span>
                    <span style={{ fontSize: '12px', fontWeight: 600, color: claim.claimed_status.toLowerCase() === 'succeeded' ? 'var(--color-brand)' : 'var(--text-secondary)' }}>
                      Claimed: {claim.claimed_status}
                    </span>
                  </div>

                  <div style={{ fontSize: '13px', color: 'var(--text-primary)', marginBottom: '8px' }}>
                    {claim.reason_for_display || 'No explanation provided.'}
                  </div>

                  <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                    Evaluated at: {new Date(claim.evaluated_at).toLocaleTimeString()}
                  </div>
                </div>

                {/* Right: Independent Verification Evidence */}
                <div style={{ padding: '16px', background: '#fafafa' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--text-muted)', letterSpacing: '0.04em' }}>
                      INDEPENDENT VERIFICATION EVIDENCE
                    </span>
                    <span
                      style={{
                        padding: '2px 6px',
                        borderRadius: '3px',
                        fontSize: '11px',
                        fontWeight: 600,
                        background: verStyle.bg,
                        color: verStyle.text,
                        border: `1px solid ${verStyle.border}`,
                      }}
                    >
                      {verifStatus}
                    </span>
                  </div>

                  {latestVerif ? (
                    <div>
                      <div style={{ fontSize: '12px', color: 'var(--text-secondary)', marginBottom: '4px' }}>
                        Endpoint read: <code>{latestVerif.evidence_reference}</code>
                      </div>
                      <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginBottom: '4px' }}>
                        Observed State: <code>{JSON.stringify(latestVerif.observed_state)}</code>
                      </div>
                      <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                        Check: {latestVerif.check_name} {latestVerif.is_final_sweep ? '(Final Sweep)' : ''}
                      </div>
                    </div>
                  ) : (
                    <div style={{ fontSize: '12px', color: 'var(--text-muted)', fontStyle: 'italic' }}>
                      No readback evidence captured.
                    </div>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
