/**
 * React hook for consuming workflow Server-Sent Events (SSE).
 * Uses browser-native EventSource for automatic reconnection and Last-Event-ID tracking.
 */

import { useEffect, useRef, useState } from 'react';
import { AuditEventSummary } from './types';

export type SSEConnectionStatus = 'idle' | 'connecting' | 'connected' | 'error' | 'closed';

export const KNOWN_SSE_EVENT_TYPES = [
  'workflow_created',
  'workflow_claimed',
  'operation_started',
  'operation_executed',
  'operation_verified',
  'workflow_status_changed',
  'workflow_resumed',
] as const;

export interface UseSSEResult {
  events: AuditEventSummary[];
  status: SSEConnectionStatus;
  error: string | null;
  isTerminal: boolean;
  close: () => void;
}

export function useSSE(workflowId?: string | null): UseSSEResult {
  const [events, setEvents] = useState<AuditEventSummary[]>([]);
  const [status, setStatus] = useState<SSEConnectionStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const [isTerminal, setIsTerminal] = useState<boolean>(false);

  const eventSourceRef = useRef<EventSource | null>(null);
  const seenIdsRef = useRef<Set<number>>(new Set());

  const close = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    setStatus('closed');
  };

  useEffect(() => {
    if (!workflowId) {
      setStatus('idle');
      setEvents([]);
      setError(null);
      setIsTerminal(false);
      seenIdsRef.current.clear();
      return;
    }

    // Reset state for new workflow stream
    setStatus('connecting');
    setError(null);
    setIsTerminal(false);
    setEvents([]);
    seenIdsRef.current.clear();

    const es = new EventSource(`/api/workflows/${encodeURIComponent(workflowId)}/events`);
    eventSourceRef.current = es;

    es.onopen = () => {
      setStatus('connected');
      setError(null);
    };

    es.onerror = () => {
      // EventSource readyState: CONNECTING (0), OPEN (1), CLOSED (2)
      if (es.readyState === EventSource.CLOSED) {
        setStatus('closed');
      } else {
        setStatus('error');
        setError('SSE connection disrupted; browser reconnecting...');
      }
    };

    const handleAuditEvent = (event: MessageEvent) => {
      try {
        const parsed = JSON.parse(event.data) as AuditEventSummary;
        if (typeof parsed?.id === 'number') {
          if (!seenIdsRef.current.has(parsed.id)) {
            seenIdsRef.current.add(parsed.id);
            setEvents((prev) => [...prev, parsed]);
          }
        }
      } catch (err) {
        // Safe handling of malformed frame without crashing UI
        console.warn('Failed to parse SSE payload:', err, event.data);
      }
    };

    // Register listeners for all specific event types emitted by backend
    KNOWN_SSE_EVENT_TYPES.forEach((type) => {
      es.addEventListener(type, handleAuditEvent as EventListener);
    });

    // Also register fallback standard message listener
    es.addEventListener('message', handleAuditEvent as EventListener);

    // Terminal completion event
    es.addEventListener('complete', () => {
      setIsTerminal(true);
      setStatus('closed');
      es.close();
    });

    return () => {
      es.close();
      eventSourceRef.current = null;
    };
  }, [workflowId]);

  return { events, status, error, isTerminal, close };
}
