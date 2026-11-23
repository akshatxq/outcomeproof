import { test, expect } from '@playwright/test';

test.describe('OutcomeProof Phantom Success E2E', () => {
  test.afterEach(async ({ request }) => {
    await request.post('http://127.0.0.1:8010/test-control/reset');
    await request.post('http://127.0.0.1:8011/test-control/reset');
  });

  test('Phantom HTTP 200 fails verification, records MISMATCH, and never reaches COMPLETED', async ({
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
        amount: 40.0,
        currency: 'USD',
        status: 'captured',
      },
    });
    expect(seedPaymentResp.ok()).toBeTruthy();

    const seedOrderResp = await request.post('http://127.0.0.1:8011/test-control/seed', {
      data: {
        order_id: orderId,
        payment_id: paymentId,
        amount: 40.0,
        currency: 'USD',
        status: 'delivered',
      },
    });
    expect(seedOrderResp.ok()).toBeTruthy();

    // 3. Inject phantom-success fault on payment mock
    const faultResp = await request.post('http://127.0.0.1:8010/test-control/fault', {
      data: { fault_type: 'phantom-success' },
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

    // 6. Assert workflow status matches backend transition policy (FAILED due to FINAL_SWEEP_MISMATCH)
    const failedBadge = page.locator('span', { hasText: /^FAILED$/ });
    await expect(failedBadge).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('FINAL_SWEEP_MISMATCH')).toBeVisible();

    // 7. Invariant: Assert the workflow NEVER reaches COMPLETED
    const completedBadge = page.locator('span', { hasText: /^COMPLETED$/ });
    await expect(completedBadge).not.toBeVisible();

    // 8. Assert UI displays MISMATCH verification evidence on Operations tab
    const opsTabBtn = page.getByRole('button', { name: /Operations & Verification/ });
    await opsTabBtn.click();
    await expect(page.getByText('MISMATCH').first()).toBeVisible();

    // 9. Assert Claims view displays CONTRADICTED checker verdict
    const claimsTabBtn = page.getByRole('button', { name: /Claims vs Independent Evidence/ });
    await claimsTabBtn.click();
    await expect(page.getByText('CONTRADICTED').first()).toBeVisible();

    // 10. Assert independent test oracle confirms ZERO refunds in external ledger
    const oracleResp = await request.get(
      `http://127.0.0.1:8010/oracle/payments/${paymentId}/refunds`
    );
    expect(oracleResp.ok()).toBeTruthy();
    const refunds = await oracleResp.json();
    expect(refunds).toHaveLength(0);

    // 11. Assert failed terminal workflow displays 'Stream ended', not 'Disconnected'
    await expect(page.getByText('Stream ended')).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('Disconnected')).not.toBeVisible();
  });
});
