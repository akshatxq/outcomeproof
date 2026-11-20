import React from 'react';
import { AuditEventSummary } from '../api';

interface EventTimelineProps {
  auditEvents: AuditEventSummary[];
}

export const EventTimeline: React.FC<EventTimelineProps> = ({ auditEvents }) => {
  // Sort chronologically by ID ascending
  const sortedEvents = [...auditEvents].sort((a, b) => a.id - b.id);

  if (sortedEvents.length === 0) {
    return (
      <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
        No audit events recorded yet.
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
      <div style={{ fontSize: '13px', color: 'var(--text-secondary)', marginBottom: '4px' }}>
        Append-Only Audit Ledger (Serialized by PostgreSQL row lock):
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        {sortedEvents.map((ev) => (
          <div
            key={ev.id}
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-color)',
              borderRadius: 'var(--radius-sm)',
              padding: '10px 14px',
              fontSize: '12px',
              display: 'flex',
              alignItems: 'flex-start',
              gap: '12px',
            }}
          >
            <span
              style={{
                fontFamily: 'monospace',
                fontSize: '11px',
                background: '#f1f5f9',
                padding: '2px 6px',
                borderRadius: '3px',
                color: 'var(--text-muted)',
              }}
            >
              #{ev.id}
            </span>

            <div style={{ flex: 1 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '4px' }}>
                <span style={{ fontWeight: 600, color: 'var(--text-primary)' }}>
                  {ev.event_type}
                </span>
                <span style={{ color: 'var(--text-muted)', fontSize: '11px' }}>
                  {new Date(ev.created_at).toLocaleTimeString()}
                </span>
              </div>

              <pre
                style={{
                  margin: 0,
                  fontSize: '11px',
                  fontFamily: 'monospace',
                  color: 'var(--text-secondary)',
                  background: '#f8fafc',
                  padding: '6px 8px',
                  borderRadius: '3px',
                  overflowX: 'auto',
                }}
              >
                {JSON.stringify(ev.details, null, 2)}
              </pre>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
