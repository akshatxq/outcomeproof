# OutcomeProof: Scope, Invariants & Known Limitations

**Audience:** Technical Reviewers, Systems Architects, and Engineering Leadership  
**Project Classification:** Architectural Reference & Production-Grade Prototype

---

## 1. Scope Breakdown: Implemented vs. Demonstrated vs. Mocked

To maintain technical credibility when presenting to founders or principal engineers, it is vital to distinguish clearly between what is production-grade, what is demonstrated, what is simulated, and what has been intentionally deferred.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        OUTCOMEPROOF SCOPE                              │
├────────────────────────────────┬───────────────────────────────────────┤
│  FULLY IMPLEMENTED IN ENGINE   │       DEMONSTRATED IN SCENARIOS       │
│  • Dual-engine state machine   │  • Canonical 2-step refund workflow   │
│  • Independent verification    │  • Ambiguous timeout & recovery       │
│  • Optimistic lease fencing    │  • Phantom success mismatch detection │
│  • PostgreSQL ACID persistence │  • Partial failure & manual resume    │
│  • SSE streaming event feed    │  • LIVE Gemini vs REPLAY execution    │
├────────────────────────────────┼───────────────────────────────────────┤
│       MOCKED / SIMULATED       │         DEFERRED (PRODUCTION)         │
│  • External Payment Gateway    │  • Multi-tenant RBAC / User Auth      │
│  • External Order System       │  • Real Stripe/Banking integrations   │
│  • In-memory failure injection │  • Distributed Redis/Kafka queues     │
│  • Ephemeral mock state stores │  • LLM telemetry SQL persistence hook │
└────────────────────────────────┴───────────────────────────────────────┘
```

---

## 2. Detailed Scope Categories

### A. Fully Implemented & Production-Grade Components
* **Dual-Engine Execution & Verification:** Decoupled execution (`execution_status`) and verification (`verification_status`). No workflow reaches `COMPLETED` without ground-truth readback.
* **Lease Fencing & Zombie Prevention:** CAS-based `lease_generation` updates in PostgreSQL guarantee that a delayed or partitioned worker process cannot overwrite newer workflow state.
* **Crash Recovery Engine:** Background polling (`SELECT FOR UPDATE SKIP LOCKED`) coupled with deterministic failpoint recovery automatically resumes interrupted workflows without duplicate external calls.
* **Client & Operation Idempotency:** Submissions enforce `Idempotency-Key` headers backed by SHA-256 payload hashing. Outbound API calls use stable deterministic keys with inquiry-before-retry logic.
* **Deterministic Policy Engine:** Pure Python code handles business policy, step expansion, retry budgets, and claim reconciliation. The LLM is never trusted to make control-plane decisions.

### B. Demonstrated Functionality
* **Canonical E-Commerce Refund Workflow:** Natural language instruction (*"Refund order ORD-101 and update its status to refunded"*) is parsed, planned into two external operations, executed, verified, and audited.
* **LIVE Gemini Integration:** Tested with `gemini-3.5-flash-lite` using the official `google-genai` SDK with strict JSON schema response MIME types.
* **Deterministic Offline REPLAY Mode:** Golden trace replay enables offline unit and E2E testing with zero network dependencies.

### C. Mocked / Simulated Components
* **External APIs (Payment & Order Services):** Rather than integrating with real payment gateways (e.g., Stripe, Adyen) or enterprise ERPs (e.g., Shopify, SAP), the repository includes lightweight FastAPI mock services running on ports `8010` and `8011`.
* **In-Memory Mock State:** Mock services store orders and payments in Python dictionaries in process memory. **Restarting the mock service resets all transactions back to default seed fixtures** (`ORD-101` in `paid` status, `PAY-101` in `succeeded` status).
* **Fault Injection Endpoints:** Controlled fault injection (`drop_connection`, `phantom_success`, `latency`) is exposed for automated recovery testing.

### D. Known Observability Gaps
* **`llm_calls` Telemetry Hook Disconnected:**
  - **Status:** The PostgreSQL table `llm_calls` and the entity model `LLMCall` (`backend/app/db/models/llm_call.py`) are fully defined in Alembic migrations and SQLAlchemy.
  - **Observation:** In `backend/app/api/routes/workflows.py#create_workflow`, `GeminiLLMAdapter.extract_intent` returns an `LLMResponse` containing `latency_ms`, `input_tokens`, and `output_tokens`.
  - **Gap:** The helper function `record_llm_call()` in `backend/app/llm/base.py` is **never called** by the workflow creation endpoint. As a result, the `llm_calls` table remains at 0 rows, and token usage and request latency are not persisted to SQL.
  - **Remedy for Production:** Hook `record_llm_call(db, workflow_id, llm_resp)` into `create_workflow()` inside the creation transaction.

### E. Intentionally Deferred Features (Not in Prototype Scope)
* **Authentication & Authorization:** No OAuth2, JWT tokens, API keys, or multi-tenant RBAC. The API is designed for internal service-mesh or trusted intranet execution.
* **Distributed Message Broker:** Uses PostgreSQL polling (`SKIP LOCKED`) rather than Redis, RabbitMQ, or Apache Kafka. This is intentional: PostgreSQL provides ACID guarantees and zero external infrastructure overhead for local development and single-cluster deployments.
* **Network-Level HTTP Cancellation:** Database fencing tokens prevent zombie workers from committing writes to PostgreSQL. They **cannot cancel an HTTP packet that has already crossed the network boundary**. Downstream idempotency is the required defense against duplicate external mutations.

---

## 3. Reliability Invariants Checklist

| Invariant | Implementation Mechanism | Limitation / Trade-off |
| :--- | :--- | :--- |
| **No Blind Retries** | Status inquiry before retry using `X-Idempotency-Key` | Downstream service must support idempotent lookup |
| **No Pre-existing Attribution** | Verifier checks timestamp `mutation_time > workflow_created_at` | Requires synchronized clocks between systems |
| **Zombie Worker Fencing** | Optimistic CAS update: `WHERE lease_generation = :gen` | Fences database writes, not outbound HTTP requests |
| **Untrusted Report LLM** | Report synthesizer receives only operational logs | Synthesizer cannot correct flawed operational logs |
| **No Exactly-Once Claims** | At-least-once dispatch + Idempotent receiver + Verification | Cannot guarantee exactly-once across uncoordinated distributed stores |
