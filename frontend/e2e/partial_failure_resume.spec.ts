import { test, expect } from '@playwright/test';

test.describe('OutcomeProof Partial Failure and Resume E2E', () => {
  test.afterEach(async ({ request }) => {
    await request.post('http://127.0.0.1:8010/test-control/reset');
    await request.post('http://127.0.0.1:8011/test-control/reset');
  });

  test('Order update failure triggers NEEDS_ATTENTION; resume completes without duplicate refund', async ({
    page,
    request,
  }) => {
    // 1. Generate unique test entities
    const randomSuffix = Math.floor(100000 + Math.random() * 900000).toString();
    const orderId = `ORD-${randomSuffix}`;
    const paymentId = `PAY-${randomSuffix}`;

    // 2. Seed mock payment and mock order services
    const seedPaymentResp = await request.post('http://127.0.0.1:8010/test-control/seed', {
      data: {
        payment_id: paymentId,
        amount: 60.0,
        currency: 'USD',
        status: 'captured',
      },
    });
    expect(seedPaymentResp.ok()).toBeTruthy();

    const seedOrderResp = await request.post('http://127.0.0.1:8011/test-control/seed', {
      data: {
        order_id: orderId,
        payment_id: paymentId,
        amount: 60.0,
        currency: 'USD',
        status: 'delivered',
      },
    });
    expect(seedOrderResp.ok()).toBeTruthy();

    // 3. Inject internal error fault on order mock (order update fails after payment succeeds)
    const faultResp = await request.post('http://127.0.0.1:8011/test-control/fault', {
      data: { fault_type: 'internal-error' },
    });
    expect(faultResp.ok()).toBeTruthy();

    // 4. Submit refund request via UI
    await page.goto('/');
    const promptInput = page.locator('textarea');
    await promptInput.fill(`Please refund order ${orderId} and update its status to refunded`);

    const submitBtn = page.getByRole('button', { name: 'Run Workflow' });
    await submitBtn.click();

    // 5. Navigate to WorkflowDetail
    await expect(page.getByText('Back to Workflows')).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole('heading', { name: new RegExp(orderId) })).toBeVisible();

    // 6. Assert workflow reaches NEEDS_ATTENTION status
    const attentionBadge = page.locator('span', { hasText: /^NEEDS_ATTENTION$/ });
    await expect(attentionBadge).toBeVisible({ timeout: 20000 });

    // 7. Verify Resume Workflow button appears in UI
    const resumeBtn = page.getByRole('button', { name: 'Resume Workflow' });
    await expect(resumeBtn).toBeVisible();

    // 8. Assert payment refund exists EXACTLY ONCE before resume in oracle
    const oracleRespBefore = await request.get(
      `http://127.0.0.1:8010/oracle/payments/${paymentId}/refunds`
    );
    expect(oracleRespBefore.ok()).toBeTruthy();
    const refundsBefore = await oracleRespBefore.json();
    expect(refundsBefore).toHaveLength(1);
    expect(refundsBefore[0].amount).toBe(60.0);

    // 9. Capture refund operation PostgreSQL attempt count before resume
    const idText = await page.locator('text=/ID: [a-f0-9-]+/').textContent();
    const workflowId = idText?.match(/ID: ([a-f0-9-]+)/)?.[1];
    expect(workflowId).toBeTruthy();

    const detailRespBefore = await request.get(
      `http://127.0.0.1:8000/api/workflows/${workflowId}`
    );
    expect(detailRespBefore.ok()).toBeTruthy();
    const detailBefore = await detailRespBefore.json();
    const refundOpBefore = detailBefore.operations.find(
      (op: { operation_type: string }) => op.operation_type === 'refund_payment'
    );
    expect(refundOpBefore).toBeDefined();
    const refundAttemptsBefore = refundOpBefore.attempts.length;
    expect(refundAttemptsBefore).toBeGreaterThanOrEqual(1);

    // 10. Switch to Audit Ledger tab to observe named SSE events
    const auditTabBtn = page.getByRole('button', { name: /Audit Ledger/ });
    await auditTabBtn.click();

    // 11. Reset order fault so retry can succeed
    const resetFaultResp = await request.post('http://127.0.0.1:8011/test-control/fault', {
      data: { fault_type: 'none' },
    });
    expect(resetFaultResp.ok()).toBeTruthy();

    // 12. Click Resume Workflow from UI
    await resumeBtn.click();

    // 13. Explicitly observe named SSE event received over EventSource without page reload
    await expect(page.getByText('workflow_resumed').first()).toBeVisible({ timeout: 15000 });

    // 14. Assert live SSE progression to COMPLETED without manual page reload
    const completedBadge = page.locator('span', { hasText: /^COMPLETED$/ });
    await expect(completedBadge).toBeVisible({ timeout: 20000 });

    // 15. Assert no additional refund execution attempt was created in PostgreSQL
    const detailRespAfter = await request.get(
      `http://127.0.0.1:8000/api/workflows/${workflowId}`
    );
    expect(detailRespAfter.ok()).toBeTruthy();
    const detailAfter = await detailRespAfter.json();
    const refundOpAfter = detailAfter.operations.find(
      (op: { operation_type: string }) => op.operation_type === 'refund_payment'
    );
    expect(refundOpAfter).toBeDefined();
    expect(refundOpAfter.attempts.length).toBe(refundAttemptsBefore);

    // 16. Assert oracle STILL reports EXACTLY ONE refund (no double-refund on resume)
    const oracleRespAfter = await request.get(
      `http://127.0.0.1:8010/oracle/payments/${paymentId}/refunds`
    );
    expect(oracleRespAfter.ok()).toBeTruthy();
    const refundsAfter = await oracleRespAfter.json();
    expect(refundsAfter).toHaveLength(1);
    expect(refundsAfter[0].amount).toBe(60.0);
    expect(refundsAfter[0].refund_id).toBe(refundsBefore[0].refund_id);

    // 17. Assert terminal SSE stream status displays 'Stream ended', not 'Disconnected'
    await expect(page.getByText('Stream ended')).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('Disconnected')).not.toBeVisible();
  });

  test('Non-terminal workflow with unexpected SSE disconnection displays Disconnected, not Stream ended', async ({
    page,
    request,
  }) => {
    // Intercept EventSource instantiation to capture the active instance
    await page.addInitScript(() => {
      const OrigEventSource = window.EventSource;
      (window as any).__lastEventSource = null;
      window.EventSource = class extends OrigEventSource {
        constructor(url: string | URL, eventSourceInitDict?: EventSourceInit) {
          super(url, eventSourceInitDict);
          (window as any).__lastEventSource = this;
        }
      };
    });

    // 1. Generate unique test entities
    const randomSuffix = Math.floor(100000 + Math.random() * 900000).toString();
    const orderId = `ORD-${randomSuffix}`;
    const paymentId = `PAY-${randomSuffix}`;

    // 2. Seed mock payment and mock order services
    await request.post('http://127.0.0.1:8010/test-control/seed', {
      data: {
        payment_id: paymentId,
        amount: 60.0,
        currency: 'USD',
        status: 'captured',
      },
    });

    await request.post('http://127.0.0.1:8011/test-control/seed', {
      data: {
        order_id: orderId,
        payment_id: paymentId,
        amount: 60.0,
        currency: 'USD',
        status: 'delivered',
      },
    });

    // 3. Inject fault so workflow pauses at NEEDS_ATTENTION (non-terminal state)
    await request.post('http://127.0.0.1:8011/test-control/fault', {
      data: { fault_type: 'internal-error' },
    });

    // 4. Submit workflow
    await page.goto('/');
    const promptInput = page.locator('textarea');
    await promptInput.fill(`Please refund order ${orderId} and update its status to refunded`);
    const submitBtn = page.getByRole('button', { name: 'Run Workflow' });
    await submitBtn.click();

    // 5. Navigate to WorkflowDetail and wait for non-terminal NEEDS_ATTENTION status
    await expect(page.getByText('Back to Workflows')).toBeVisible({ timeout: 15000 });
    const attentionBadge = page.locator('span', { hasText: /^NEEDS_ATTENTION$/ });
    await expect(attentionBadge).toBeVisible({ timeout: 20000 });

    // 6. Verify SSE connection was active
    await expect(page.getByText(/Live SSE|Connecting/)).toBeVisible();

    // 7. Induce unexpected SSE closure on non-terminal workflow
    await page.evaluate(() => {
      const es = (window as any).__lastEventSource;
      if (es) {
        es.close();
        es.dispatchEvent(new Event('error'));
      }
    });

    // 8. Assert non-terminal workflow displays 'Disconnected', never 'Stream ended'
    await expect(page.getByText('Disconnected')).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('Stream ended')).not.toBeVisible();
  });
});
