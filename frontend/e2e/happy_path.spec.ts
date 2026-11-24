import { test, expect } from '@playwright/test';

test.describe('OutcomeProof Happy Path E2E', () => {
  test.afterEach(async ({ request }) => {
    await request.post('http://127.0.0.1:8010/test-control/reset');
    await request.post('http://127.0.0.1:8011/test-control/reset');
  });

  test('Submits refund request, streams SSE audit events, and updates to COMPLETED with verified claims', async ({
    page,
    request,
  }) => {
    // 1. Generate unique test entities
    const randomSuffix = Math.floor(100000 + Math.random() * 900000).toString();
    const orderId = `ORD-${randomSuffix}`;
    const paymentId = `PAY-${randomSuffix}`;

    // 2. Seed mock payment and mock order services through explicit test-control endpoints
    const seedPaymentResp = await request.post('http://127.0.0.1:8010/test-control/seed', {
      data: {
        payment_id: paymentId,
        amount: 50.0,
        currency: 'USD',
        status: 'captured',
      },
    });
    expect(seedPaymentResp.ok()).toBeTruthy();

    const seedOrderResp = await request.post('http://127.0.0.1:8011/test-control/seed', {
      data: {
        order_id: orderId,
        payment_id: paymentId,
        amount: 50.0,
        currency: 'USD',
        status: 'delivered',
      },
    });
    expect(seedOrderResp.ok()).toBeTruthy();

    // 3. Navigate to OutcomeProof frontend
    await page.goto('/');
    await expect(page.getByText('OutcomeProof', { exact: true })).toBeVisible();
    await expect(page.getByText('Agent Outcome Verification')).toBeVisible();

    // 4. Fill in natural-language workflow prompt and submit
    const promptInput = page.locator('textarea');
    await expect(promptInput).toBeVisible();
    await promptInput.fill(`Please refund order ${orderId} and update its status to refunded`);

    const submitBtn = page.getByRole('button', { name: 'Run Workflow' });
    await expect(submitBtn).toBeEnabled();
    await submitBtn.click();

    // 5. Verify automatic transition to WorkflowDetail view
    await expect(page.getByText('Back to Workflows')).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole('heading', { name: new RegExp(orderId) })).toBeVisible();

    // Verify provider/model badge is rendered accurately
    await expect(page.getByTestId('provider-model-badge')).toBeVisible();
    await expect(page.getByText('REPLAY · Deterministic')).toBeVisible();

    // 6. Verify SSE connection is active
    await expect(page.getByText(/Live SSE|Connecting/)).toBeVisible();

    // 7. Verify real SSE audit events stream into the UI without manual page reload
    const auditTabBtn = page.getByRole('button', { name: /Audit Ledger/ });
    await expect(auditTabBtn).toBeVisible();
    await auditTabBtn.click();

    // Verify at least one real audit event appears
    await expect(
      page.getByText(/workflow_created|operation_started|workflow_claimed/).first()
    ).toBeVisible({ timeout: 15000 });

    // 8. Verify workflow progresses to COMPLETED via real-time SSE updates
    const completedBadge = page.locator('span', { hasText: /^COMPLETED$/ });
    await expect(completedBadge).toBeVisible({ timeout: 20000 });

    // 9. Verify operations view displays VERIFIED postcondition evidence
    const opsTabBtn = page.getByRole('button', { name: /Operations & Verification/ });
    await opsTabBtn.click();
    await expect(page.getByText('VERIFIED').first()).toBeVisible();

    // 10. Verify claims view displays SUPPORTED claim-checker verdict
    const claimsTabBtn = page.getByRole('button', { name: /Claims vs Independent Evidence/ });
    await claimsTabBtn.click();
    await expect(page.getByText('SUPPORTED').first()).toBeVisible();

    // 11. Verify terminal SSE connection status displays 'Stream ended', not 'Disconnected'
    await expect(page.getByText('Stream ended')).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('Disconnected')).not.toBeVisible();
  });
});
