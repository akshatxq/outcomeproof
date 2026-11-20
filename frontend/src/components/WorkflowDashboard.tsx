import React, { useState, useEffect, useCallback } from 'react';
import { listWorkflows, WorkflowSummaryResponse, WorkflowStatus, ApiClientError } from '../api';
import { CreateWorkflow } from './CreateWorkflow';
import { WorkflowList } from './WorkflowList';

interface WorkflowDashboardProps {
  onSelectWorkflow: (workflowId: string) => void;
}

export const WorkflowDashboard: React.FC<WorkflowDashboardProps> = ({ onSelectWorkflow }) => {
  const [workflows, setWorkflows] = useState<WorkflowSummaryResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<WorkflowStatus | undefined>(undefined);
  const [offset, setOffset] = useState(0);
  const limit = 10;

  const fetchWorkflows = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listWorkflows({ limit, offset, status: statusFilter });
      setWorkflows(data.items);
      setTotal(data.total);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`Failed to load workflows: [${err.status}] ${err.detail}`);
      } else {
        setError('Failed to connect to OutcomeProof API server.');
      }
    } finally {
      setLoading(false);
    }
  }, [offset, limit, statusFilter]);

  useEffect(() => {
    fetchWorkflows();
  }, [fetchWorkflows]);

  const handleStatusFilterChange = (status?: WorkflowStatus) => {
    setStatusFilter(status);
    setOffset(0); // Reset to first page
  };

  const handleWorkflowCreated = (workflowId: string) => {
    fetchWorkflows();
    onSelectWorkflow(workflowId);
  };

  return (
    <div>
      <CreateWorkflow onWorkflowCreated={handleWorkflowCreated} />

      <WorkflowList
        workflows={workflows}
        total={total}
        loading={loading}
        error={error}
        statusFilter={statusFilter}
        onStatusFilterChange={handleStatusFilterChange}
        offset={offset}
        limit={limit}
        onPageChange={setOffset}
        onSelectWorkflow={onSelectWorkflow}
        onRefresh={fetchWorkflows}
      />
    </div>
  );
};
