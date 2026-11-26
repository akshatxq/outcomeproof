# OutcomeProof Technical Implementation & Architecture Guide

**Topic:** Deep Technical Foundations, System Invariants, and Trade-Off Analysis  
**Audience:** Principal Engineers, Architects, and Technical Interviewers

---

## 1. Motivation: The Distributed Reliability Dilemma in Agentic AI

Autonomous AI agents are being entrusted with real-world side effects: making payments, issuing refunds, provisioning cloud infrastructure, modifying ERP records, and executing trades.

However, LLMs possess no innate model of:
- Network partitions or dropped TCP sockets.
- Asynchronous eventual consistency.
- Idempotency and duplicate suppression.
- Concurrency control and optimistic lease fencing.

When an LLM agent executes tools via function calling, it relies entirely on return values. If an external API returns `HTTP 200 OK`, the LLM assumes the side effect is complete. If the connection drops or times out with `HTTP 504`, naive agents either give up (leaving workflows in a half-finished state) or blindly retry (causing double charges or duplicate refunds).

**OutcomeProof** was built to provide an industrial-strength execution and verification harness around AI agents.

---

## 2. Core Architectural Pillars

### Pillar 1: Strict Separation of Policy and Intelligence
* **The LLM is an Intent Parser, Not an Orchestrator:** The LLM's role is strictly confined to parsing messy, natural-language human requests into a validated, typed schema.
* **Deterministic Planning:** Once intent (`refund_order`) and entities (`order_id: ORD-101`) are extracted, deterministic Python code hydrates the required context from the database/services and compiles the execution plan.
* **Zero Probabilistic Execution:** No LLM is in the critical execution loop. Step sequencing, dependency graphs, retry limits, and timeout thresholds are 100% deterministic code.

### Pillar 2: Three Orthogonal Status Dimensions
Most workflow engines use a single `status` column (e.g. `PENDING`, `RUNNING`, `SUCCESS`, `FAILED`). This creates dangerous ambiguity: does `SUCCESS` mean the HTTP request succeeded, or does it mean the business outcome was verified?

OutcomeProof disentangles this into three independent dimensions:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        THREE STATUS DIMENSIONS                         │
├────────────────────────────────────────────────────────────────────────┤
│ 1. workflow_status (Top-Level Workflow Lifecycle)                     │
│    QUEUED ──► RUNNING ──► [ COMPLETED | FAILED | NEEDS_ATTENTION ]     │
├────────────────────────────────────────────────────────────────────────┤
│ 2. execution_status (Per-Operation HTTP Call Outcome)                 │
│    PENDING ──► IN_PROGRESS ──► [ SUCCEEDED | FAILED | UNKNOWN ]        │
├────────────────────────────────────────────────────────────────────────┤
│ 3. verification_status (Per-Operation Ground-Truth Readback)          │
│    NOT_CHECKED ──► [ VERIFIED | MISMATCH | UNRESOLVED ]                │
└────────────────────────────────────────────────────────────────────────┘
```

A workflow **can never enter `COMPLETED`** unless every operation has `verification_status == VERIFIED`.

---

## 3. Distributed Invariants & Recovery Mechanics

### A. Zombie Worker Prevention via CAS Fencing
In distributed systems, worker processes can experience network partitions, garbage collection pauses, or CPU starvation. A worker thought to be dead might suddenly wake up and attempt to commit stale state.

**How OutcomeProof Solves This:**
1. Workflows have a `lease_generation` integer column in PostgreSQL.
2. When a worker claims a workflow, it atomically updates:
   ```sql
   UPDATE workflows 
   SET lease_owner = :worker_id,
       lease_generation = lease_generation + 1,
       lease_expires_at = NOW() + INTERVAL '15 seconds',
       workflow_status = 'RUNNING'
   WHERE id = :workflow_id 
     AND (lease_expires_at < NOW() OR workflow_status = 'QUEUED');
   ```
3. Every state transition executed by that worker must pass the expected `lease_generation`:
   ```sql
   UPDATE workflows 
   SET workflow_status = :new_status,
       updated_at = NOW()
   WHERE id = :workflow_id 
     AND lease_generation = :expected_generation;
   ```
4. If a second worker stole the job while the first worker was frozen, the generation has incremented. The first worker's write affects 0 rows, immediately triggering a `FencingError` and terminating that worker's loop.

> [!IMPORTANT]
> **Fencing Boundary:** Fencing protects database state in PostgreSQL. It does *not* prevent an external HTTP call that has already been dispatched over the wire. This is why downstream idempotency is required.

---

### B. Idempotency Hierarchy (Two Separate Levels)
OutcomeProof enforces idempotency at two distinct system boundaries:

#### Level 1: Client Ingestion Idempotency
- **Purpose:** Prevents duplicate workflow creation from double-clicks or client retries.
- **Mechanism:** The client provides an `Idempotency-Key` header. The backend computes `request_hash = SHA256(prompt)`.
- **Constraint:** A unique index on `client_idempotency.idempotency_key` guarantees that:
  - Exact match (`key` + `hash`) returns the existing workflow without replanning.
  - Mismatch (`key` reused with different prompt) returns `HTTP 409 Conflict`.

#### Level 2: Downstream Operation Idempotency
- **Purpose:** Prevents duplicate charges/refunds when calling third-party services.
- **Mechanism:** During plan compilation, every operation is assigned a deterministic, stable `idempotency_key` (persisted in `operations.idempotency_key`).
- **Inquiry Before Retry:** If an API call fails with a network drop or `HTTP 504 Gateway Timeout`, the worker **does not retry blindly**. It uses `find_existing_effect` with that stable key to ask the downstream service: *"Did you already process this key?"*
  - If yes $\rightarrow$ marked `SUCCEEDED` without re-dispatching.
  - If no $\rightarrow$ safe to retry.

---

### C. Independent Verification & The Timestamp Invariant
The `VerificationEngine` is completely decoupled from the `OperationExecutor`:
1. It does not reuse the executor's HTTP connection or trust its memory state.
2. It queries downstream read-only oracle endpoints directly (`GET /v1/payments/{id}`, `GET /v1/orders/{id}`).
3. **The Timestamp Invariant:** To prevent falsely attributing an old, pre-existing refund to the current workflow, the verifier checks:
   $$\text{mutation\_timestamp} > \text{workflow\_created\_at}$$
   If an order or payment shows a refund that occurred *prior* to workflow creation, verification rejects it as invalid evidence.

---

## 4. Why We Do Not Claim Exactly-Once Execution

In distributed systems, claiming "exactly-once execution" across multiple independent third-party services is mathematically impossible (the Two Generals' Problem).

Instead, OutcomeProof achieves **effectively-once business semantics** through:
1. **At-least-once dispatch** with bounded retries.
2. **Idempotent consumers** using stable keys.
3. **Optimistic lease fencing** to discard zombie workers.
4. **Independent verification** to audit ground-truth state.

---

## 5. Frequently Asked Interview / Founder Questions

### Q1: Why use PostgreSQL instead of Redis or Kafka for queueing?
**Answer:** PostgreSQL provides ACID transactional coupling between workflow state and job leasing. Using `SELECT ... FOR UPDATE SKIP LOCKED`, we claim jobs, increment lease generation tokens, and persist audit logs inside atomic transactions. If a worker fails, PostgreSQL automatically handles connection cleanup without requiring a secondary distributed consensus coordinator (like ZooKeeper or Raft).

### Q2: What prevents the report LLM from hallucinating success?
**Answer:** The report synthesis LLM is completely isolated from verification. It receives only execution telemetry logs and has zero access to verifier verdicts. Furthermore, the report LLM is not in the control plane—it cannot update the workflow status in PostgreSQL.

### Q3: How do you handle a permanent downstream API failure?
**Answer:** If retries are exhausted or verification detects a persistent mismatch, the workflow transitions to `NEEDS_ATTENTION` (if partially completed and recoverable) or `FAILED` (if unrecoverable). A human operator can inspect the exact point of failure on the dashboard and click "Resume" once the downstream service is healthy.
