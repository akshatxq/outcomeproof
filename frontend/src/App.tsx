import React, { useState } from 'react';
import { WorkflowDashboard } from './components/WorkflowDashboard';
import { WorkflowDetail } from './components/WorkflowDetail';

export const App: React.FC = () => {
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<string | null>(null);

  return (
    <div style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
      {/* Top Navigation Bar */}
      <header
        style={{
          borderBottom: '1px solid var(--border-color)',
          background: 'var(--bg-surface)',
          padding: '14px 24px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <span
            onClick={() => setSelectedWorkflowId(null)}
            style={{
              fontSize: '18px',
              fontWeight: 700,
              color: 'var(--color-brand)',
              letterSpacing: '-0.02em',
              cursor: 'pointer',
            }}
          >
            OutcomeProof
          </span>
          <span
            style={{
              fontSize: '11px',
              padding: '2px 8px',
              borderRadius: 'var(--radius-sm)',
              background: '#eff6ff',
              color: 'var(--color-brand)',
              fontWeight: 600,
              border: '1px solid #dbeafe',
            }}
          >
            Agent Outcome Verification
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '16px', fontSize: '13px', color: 'var(--text-secondary)' }}>
          <span>PostgreSQL Durable Ledger</span>
          <span style={{ color: 'var(--border-color)' }}>|</span>
          <span style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <span style={{ width: '8px', height: '8px', borderRadius: '50%', background: 'var(--color-success)' }} />
            API Connected
          </span>
        </div>
      </header>

      {/* Main Content Area */}
      <main style={{ flex: 1, padding: '24px', maxWidth: '1240px', margin: '0 auto', width: '100%' }}>
        {selectedWorkflowId ? (
          <WorkflowDetail
            workflowId={selectedWorkflowId}
            onBack={() => setSelectedWorkflowId(null)}
          />
        ) : (
          <WorkflowDashboard onSelectWorkflow={(id) => setSelectedWorkflowId(id)} />
        )}
      </main>
    </div>
  );
};
