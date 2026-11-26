# OutcomeProof Founder Demonstration Script

**Target Audience:** Founder / Technical Leadership at Latent Flux AI  
**Goal:** Deliver a crisp, confident, 10-minute technical demonstration showcasing evidence-based outcome verification, dual-engine lifecycle separation, and ambiguous failure recovery.

---

## 1. Pre-Demo Setup & Sanity Checks (5 Minutes Before)

Ensure all 5 services are active and reachable:

```bash
# Check port bindings
lsof -i :8000  # Backend API
lsof -i :8010  # Mock Payment API
lsof -i :8011  # Mock Order API
lsof -i :5173  # Vite React Dashboard
lsof -i :15432 # Docker PostgreSQL 16
```

If the development stack is not already running, start it from repository root:
```bash
bash scripts/run_dev.sh
```

### URLs:
- **Web Dashboard:** [http://127.0.0.1:5173](http://127.0.0.1:5173)
- **Backend Health Check:** [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)
- **Mock Payment Store:** [http://127.0.0.1:8010/v1/payments](http://127.0.0.1:8010/v1/payments)
- **Mock Order Store:** [http://127.0.0.1:8011/v1/orders/ORD-101](http://127.0.0.1:8011/v1/orders/ORD-101)

---

## 2. Verified Reference Run Record

For inspection or reference during the presentation, a complete live workflow is recorded in the PostgreSQL development database:

- **Recorded Workflow ID:** `11fcc638-5869-4bf9-bee6-f6c7d18eced6`
- **Execution Mode:** `LIVE` (Google Gemini API via official SDK)
- **Model / Provider:** `google` (`gemini-3.5-flash-lite`)
- **Final Lifecycle Status:** `COMPLETED`
- **Verification Verdict:** `VERIFIED` across both operations
- **Direct Link in Dashboard:** `http://127.0.0.1:5173/workflows/11fcc638-5869-4bf9-bee6-f6c7d18eced6`

> [!NOTE]
> If you wish to demonstrate a fresh workflow live in front of the founder, ensure `ORD-101` in the Mock Order API is in `paid` status (or restart the mock servers to reset in-memory state). Do not repeat refunds on an already-refunded order without resetting mock state.

---

## 3. Step-by-Step Demo Narrative (The 10-Minute Arc)

### Step 1: Frame the Problem (2 minutes)
**Say to the Founder:**
> *"Autonomous agents executing real-world business actions suffer from what we call 'The Agent Mirage'. When an LLM calls an API, receiving an HTTP 200 or an optimistic return value is often treated as proof that the business effect occurred. In reality, downstream systems fail asynchronously, gateways time out, and workers crash. OutcomeProof was built to enforce a fundamental rule: **execution is not verification**."*

---

### Step 2: Open Dashboard & Show Initial State (1 minute)
1. Open [http://127.0.0.1:5173](http://127.0.0.1:5173).
2. Point to the UI:
   - Workflow submission form with client idempotency key generation.
   - Live workflow ledger backed by Server-Sent Events (SSE).
   - Show the recorded reference workflow `11fcc638-5869-4bf9-bee6-f6c7d18eced6` or prepare a new run.

---

### Step 3: Enter the Canonical Prompt (1 minute)
Enter the canonical prompt into the input box:
```text
Refund order ORD-101 and update its status to refunded.
```
Click **"Run Workflow"**.

**Explain what happens under the hood:**
1. **Idempotency Header:** The browser attaches a unique UUID `Idempotency-Key` and computes a SHA-256 hash of the prompt.
2. **Outside the DB Transaction:**
   - The backend calls the LLM adapter (`GeminiLLMAdapter` in LIVE mode).
   - Gemini parses the natural language prompt into structured JSON:
     ```json
     { "intent": "refund_order", "entities": { "order_id": "ORD-101" } }
     ```
   - Strict Pydantic validators confirm the intent schema.
   - The **Deterministic Planner** queries `Mock Order API` for `ORD-101` and retrieves `PAY-101` and amount `50.0 USD`. It deterministically generates a 2-step plan.
3. **Atomic Transaction:** The database inserts the workflow, the two operations, the initial audit log, and client idempotency record in one ACID transaction.

---

### Step 4: Explain Real-Time Execution on the Dashboard (3 minutes)
Watch the workflow card transition in real time via SSE:

1. **Provider Badge:**
   - Point out the badge at the top: `LIVE · Gemini` (or `REPLAY · Deterministic` in offline mode).
   - Explain that this reflects the actual provider recorded in the database entity, not a mock UI flag.

2. **The 3 Independent Status Dimensions:**
   - **Top Level:** `workflow_status` (`RUNNING` $\rightarrow$ `COMPLETED`).
   - **Per-Operation:** `execution_status` (`SUCCEEDED`).
   - **Per-Operation:** `verification_status` (`VERIFIED`).
   - Highlight: *"Notice that even when Step 1 and Step 2 show `execution_status: SUCCEEDED`, the workflow is NOT yet completed. It waits for the independent verification sweep."*

3. **Operation 1 (Payment Refund):**
   - Dispatches `POST /v1/refunds` with stable header `X-Idempotency-Key`.
   - Records an `AgentClaim` that the refund was processed.

4. **Operation 2 (Order Status Update):**
   - Dispatches `PATCH /v1/orders/ORD-101` with status `"refunded"`.
   - Records an `AgentClaim` that the order was marked refunded.

---

### Step 5: Highlight Independent Verification (2 minutes)
Direct the founder's attention to the **Verification Results** table:

1. **Decoupled Verification Engine:**
   - *"The verifier does not reuse the executor's HTTP connection or trust its return payload."*
   - *"It executes an independent readback directly to `GET /v1/payments/PAY-101` and `GET /v1/orders/ORD-101`."*
2. **Timestamp Postcondition Defense:**
   - *"The verifier checks that the refund timestamp is strictly after the workflow's submission time. This prevents the agent from falsely attributing an old, pre-existing refund to the current workflow."*
3. **Deterministic Claim Checker:**
   - *"Our pure Python `ClaimChecker` contrasts the claims against observed evidence. Both are confirmed. Only now does the workflow transition to `COMPLETED`."*

---

### Step 6: Walk Through the Audit Trail (1 minute)
Scroll down to the **Audit Events** table:

- Point out the 9 sequential audit events:
  1. `workflow_created`
  2. `workflow_claimed` (Worker ID + Lease Generation 1)
  3. `operation_started` (Step 1)
  4. `operation_executed` (Step 1 SUCCEEDED)
  5. `operation_verified` (Step 1 VERIFIED)
  6. `operation_started` (Step 2)
  7. `operation_executed` (Step 2 SUCCEEDED)
  8. `operation_verified` (Step 2 VERIFIED)
  9. `workflow_status_changed` (RUNNING $\rightarrow$ COMPLETED)
- Emphasize: *"This audit ledger is append-only. Every lease acquisition, execution attempt, and verification verdict is permanently recorded for regulatory or compliance auditability."*

---

## 4. Addressing Founder Follow-up Questions

| Founder Question | Concise Engineering Response |
| :--- | :--- |
| *"What happens if the worker process crashes after refunding the payment?"* | *"The worker holds a 15-second heartbeat lease. When it crashes, the lease expires. A recovery worker steals the job via `SELECT FOR UPDATE SKIP LOCKED`, inspects Step 1 using its stable idempotency key, sees it already succeeded on the gateway, skips re-executing it, and proceeds straight to Step 2."* |
| *"What if the payment gateway returns a 504 Gateway Timeout?"* | *"We treat 504 as an ambiguous failure. The engine does NOT blindly retry. It issues an inquiry with the stable idempotency key to discover whether the refund occurred. If yes, it marks it succeeded; if no, it safely retries within a bounded budget."* |
| *"Why not let an LLM write the recovery code or verify the output?"* | *"LLMs are probabilistic; distributed systems safety requires deterministic invariants. We use the LLM solely to extract intent from natural language. All planning, execution, fencing, and verification are 100% deterministic code."* |
