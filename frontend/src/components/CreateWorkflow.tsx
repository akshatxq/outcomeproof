import React, { useState, useRef } from 'react';
import { createWorkflow, ApiClientError } from '../api';

interface CreateWorkflowProps {
  onWorkflowCreated: (workflowId: string) => void;
}

export const CreateWorkflow: React.FC<CreateWorkflowProps> = ({ onWorkflowCreated }) => {
  const [prompt, setPrompt] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  
  // Track idempotency key for retries of the same prompt
  const activeSubmissionKeyRef = useRef<string | null>(null);
  const lastSubmittedPromptRef = useRef<string>('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedPrompt = prompt.trim();
    if (!trimmedPrompt) return;

    // Reset idempotency key only if prompt has changed since last submission
    if (trimmedPrompt !== lastSubmittedPromptRef.current) {
      activeSubmissionKeyRef.current = null;
    }
    lastSubmittedPromptRef.current = trimmedPrompt;

    setIsSubmitting(true);
    setError(null);

    try {
      const result = await createWorkflow(
        trimmedPrompt,
        activeSubmissionKeyRef.current || undefined
      );
      // Success: clean up state
      activeSubmissionKeyRef.current = null;
      lastSubmittedPromptRef.current = '';
      setPrompt('');
      onWorkflowCreated(result.workflow.id);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`[${err.status}] ${err.detail}`);
      } else {
        setError('Failed to create workflow. Please check your network connection.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border-color)',
        borderRadius: 'var(--radius-lg)',
        padding: '20px 24px',
        marginBottom: '24px',
        boxShadow: 'var(--shadow-sm)',
      }}
    >
      <h2 style={{ fontSize: '16px', fontWeight: 600, marginBottom: '8px' }}>
        Create Natural Language Workflow
      </h2>
      <p style={{ color: 'var(--text-secondary)', fontSize: '13px', marginBottom: '16px' }}>
        Submit a task instruction. Intent extraction, verification parameters, and deterministic plans are generated automatically.
      </p>

      <form onSubmit={handleSubmit}>
        <div style={{ display: 'flex', gap: '12px', alignItems: 'flex-start' }}>
          <textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="e.g. Please refund order ORD-101 and update its status to refunded"
            disabled={isSubmitting}
            rows={2}
            style={{
              flex: 1,
              padding: '10px 12px',
              fontSize: '14px',
              fontFamily: 'inherit',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-md)',
              resize: 'vertical',
              outline: 'none',
            }}
          />
          <button
            type="submit"
            disabled={isSubmitting || !prompt.trim()}
            style={{
              padding: '10px 18px',
              background: 'var(--color-brand)',
              color: '#ffffff',
              border: 'none',
              borderRadius: 'var(--radius-md)',
              fontWeight: 600,
              fontSize: '14px',
              opacity: isSubmitting || !prompt.trim() ? 0.6 : 1,
              cursor: isSubmitting || !prompt.trim() ? 'not-allowed' : 'pointer',
              whiteSpace: 'nowrap',
            }}
          >
            {isSubmitting ? 'Submitting...' : 'Run Workflow'}
          </button>
        </div>

        {error && (
          <div
            style={{
              marginTop: '12px',
              padding: '10px 14px',
              background: '#fef2f2',
              border: '1px solid #fecaca',
              borderRadius: 'var(--radius-md)',
              color: 'var(--color-danger)',
              fontSize: '13px',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
            }}
          >
            <span>{error}</span>
            <span style={{ fontSize: '11px', color: '#991b1b' }}>(Retrying reuses idempotency key)</span>
          </div>
        )}
      </form>
    </div>
  );
};
