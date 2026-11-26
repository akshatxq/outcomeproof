# OutcomeProof System Architecture

## 1. System Overview & Core Philosophy

OutcomeProof is an evidence-based execution and verification framework designed to solve the **Agent Mirage** and **Ambiguous Failure** problem inherent in autonomous AI workflows.

### The Problem It Solves
When autonomous agents interact with real-world business systems (payment gateways, order management systems, inventory stores):
1. **The Agent Mirage:** LLMs frequently hallucinate task completion based on partial execution or equate an `HTTP 200` gateway acknowledgment with confirmed downstream state mutation.
2. **Ambiguous Failures:** Network drops, connection timeouts (`HTTP 504`), and worker process crashes leave requests in an indeterminate state. Blind retries without verification create duplicate charges, multiple refunds, or corrupted state.
3. **Phantom Success:** A downstream service may return `HTTP 200` without actually committing the mutation due to internal asynchronous failures, race conditions, or gateway bugs.

### Core Architectural Invariants
* **PostgreSQL is the Sole Source of Truth:** All workflow transitions, operations, attempts, verification evidence, and audit logs are durably stored in PostgreSQL.
* **Separation of Concerns (Execution != Verification):** Low-level API dispatch (`execution_status`) is decoupled from ground-truth verification (`verification_status`). A workflow is **never marked `COMPLETED`** without independent verification readback.
* **Deterministic Code Controls Policy:** LLMs are restricted strictly to natural language intent extraction. Planning, execution sequencing, retry policy, fencing, and verification are 100% deterministic code.
* **Untrusted Report LLM:** The reporting layer never receives verifier verdicts and never has the authority to transition workflow states.
* **Zero Blind Retries & Stable Idempotency:** Ambiguous failures trigger status inquiries using persistent, deterministic idempotency keys before any retry is dispatched.
* **No Pre-existing Attribution:** Verifiers check creation timestamps on downstream records to ensure pre-existing mutations are never credited to the current workflow.
* **No Exactly-Once Claims:** Networked distributed systems achieve at-least-once execution paired with idempotent consumers, lease fencing, and independent verification.

---

## 2. Technology Stack

| Component | Technology | Rationale |
| :--- | :--- | :--- |
| **Backend API** | FastAPI (Python 3.12) | Asynchronous request handling, RFC 7807 error responses, dependency injection |
| **Database** | PostgreSQL 16 (psycopg 3) | ACID transactions, `SELECT ... FOR UPDATE SKIP LOCKED` job queues, JSONB storage |
| **ORM & Migrations** | SQLAlchemy 2.0 & Alembic | Typed entity modeling, transactional schema migrations |
| **LLM Integration** | Google GenAI SDK (`google-genai`) | Structured JSON extraction with `gemini-3.5-flash-lite` |
| **Offline LLM** | Replay Adapter (Golden Traces) | Deterministic, offline, zero-network unit and E2E testing |
| **Worker Daemon** | Background Thread/Process | Continuous polling, optimistic lease fencing, background heartbeats |
| **Frontend** | React 18, Vite, TypeScript, Tailwind | Real-time reactive dashboard, Server-Sent Events (SSE) stream listener |
| **Testing** | Pytest, Playwright, Ruff | 140 backend tests, 4 browser E2E tests, strict linting/formatting |

---

## 3. High-Level Architecture Diagram

```mermaid
graph TB
    subgraph Client["Frontend Layer (React 18 + Vite)"]
        UI["React Web Dashboard\n(http://127.0.0.1:5173)"]
        SSE_Client["SSE Event Listener\n(Last-Event-ID Replay)"]
    end

    subgraph API["FastAPI Backend Layer (Port 8000)"]
        Routes["REST Endpoints\n(/api/workflows)"]
        SSE_Route["SSE Event Stream\n(/api/workflows/{id}/events)"]
        Validator["Intent Validator\n(Pydantic Strict Validation)"]
        Planner["Deterministic Operation Planner\n(Hydrates Order State & Synthesizes Steps)"]
    end

    subgraph LLM["LLM Integration Layer"]
        AdapterSelector{"DEFAULT_EXECUTION_MODE"}
        GeminiAdapter["GeminiLLMAdapter\n(google-genai SDK)\nmodel: gemini-3.5-flash-lite"]
        ReplayAdapter["ReplayLLMAdapter\n(Deterministic Golden Traces)"]
        GeminiCloud["Google Gemini API\n(Live Cloud Service)"]
    end

    subgraph DB["PostgreSQL 16 Storage (Port 15432)"]
        T_Workflows[("workflows")]
        T_Operations[("operations")]
        T_Attempts[("operation_attempts")]
        T_Claims[("agent_claims")]
        T_Verification[("verification_results")]
        T_Audit[("audit_events")]
        T_Idemp[("client_idempotency")]
        T_LLM[("llm_calls")]
    end

    subgraph Worker["Background Worker Daemon"]
        QueuePoller["Job Poller\n(SELECT FOR UPDATE SKIP LOCKED)"]
        LeaseManager["Lease Fencing Manager\n(CAS lease_generation increment)"]
        Heartbeat["Background Heartbeat Thread\n(15s Lease / 5s Interval)"]
        Executor["Operation Executor\n(Stable Idempotency & Bounded Retries)"]
        Verifier["Independent Verification Engine\n(Direct Oracle Readback)"]
        ClaimChecker["Deterministic Claim Checker\n(Reconciles Claim vs Observed Evidence)"]
    end

    subgraph External["External Mock Services"]
        MockPayment["Mock Payment Gateway (Port 8010)\n(/v1/payments, /v1/refunds)"]
        MockOrder["Mock Order System (Port 8011)\n(/v1/orders/{id})"]
    end

    %% Client to API
    UI -->|"POST /api/workflows\n(Idempotency-Key Header)"| Routes
    UI -->|"GET /api/workflows/{id}"| Routes
    SSE_Route -.->|"Server-Sent Events Stream"| SSE_Client

    %% Route to LLM
    Routes --> AdapterSelector
    AdapterSelector -->|"LIVE Mode"| GeminiAdapter
    AdapterSelector -->|"REPLAY Mode"| ReplayAdapter
    GeminiAdapter -->|"Outbound REST/gRPC"| GeminiCloud

    %% Route to Planning & DB
    Routes -->|"Structured JSON"| Validator
    Validator -->|"Validated Intent"| Planner
    Planner -->|"Preflight Hydration Query"| MockOrder
    Routes -->|"Atomic Transaction\n(Workflow + Operations + Audit + Idemp)"| DB

    %% Worker Execution
    QueuePoller -->|"Claim Next Job"| T_Workflows
    LeaseManager -->|"CAS Fencing Update"| T_Workflows
    Heartbeat -->|"Renew Lease"| T_Workflows
    QueuePoller --> Executor

    %% Executor to External
    Executor -->|"POST /v1/refunds\n(X-Idempotency-Key)"| MockPayment
    Executor -->|"PATCH /v1/orders/{id}\n(X-Idempotency-Key)"| MockOrder
    Executor -->|"Record Attempt & Claim"| T_Attempts
    Executor -->|"Record Claim"| T_Claims

    %% Verification Engine
    Verifier -->|"Direct Read: GET /v1/payments/{id}"| MockPayment
    Verifier -->|"Direct Read: GET /v1/orders/{id}"| MockOrder
    Verifier -->|"Persist Evidence"| T_Verification
    Verifier --> ClaimChecker
    ClaimChecker -->|"Final Status Transition\n(COMPLETED / FAILED / NEEDS_ATTENTION)"| T_Workflows
    ClaimChecker -->|"Append Audit Record"| T_Audit
```

---

## 4. Component Responsibilities & Lifecycle

### A. Three Independent Status Dimensions
OutcomeProof maintains three strictly orthogonal status dimensions to avoid conflating orchestrator state with execution results or verification truth:

```mermaid
classDiagram
    class WorkflowStatus {
        <<Lifecycle State>>
        QUEUED
        RUNNING
        PAUSED
        NEEDS_ATTENTION
        COMPLETED
        FAILED
    }
    class ExecutionStatus {
        <<Low-Level Dispatch Outcome>>
        PENDING
        IN_PROGRESS
        SUCCEEDED
        FAILED
        UNKNOWN
    }
    class VerificationStatus {
        <<Independent Readback Verdict>>
        NOT_CHECKED
        VERIFIED
        MISMATCH
        UNRESOLVED
    }
```

1. **`workflow_status` (Workflow Lifecycle):** Tracks top-level execution, worker lease assignment, and terminal lifecycle state in the `workflows` table.
2. **`execution_status` (Operation Execution):** Tracks whether the HTTP request dispatched to the external system succeeded, failed, or timed out in the `operations` and `operation_attempts` tables.
3. **`verification_status` (Ground-Truth Verification):** Evaluated independently by reading downstream state. Can be `VERIFIED` (matches postcondition), `MISMATCH` (contradicts claimed success), or `UNRESOLVED` (indeterminate readback).

---

### B. Request Ingestion & Planning (Outside DB Transaction)
When a user submits a prompt (e.g., *"Refund order ORD-101 and update its status to refunded"*):
1. **Client Idempotency Check:** The request includes an `Idempotency-Key` header. The database checks `client_idempotency`. If a matching key with identical request hash exists, the existing workflow is returned. If the hash differs, `HTTP 409 Conflict` is returned.
2. **Intent Extraction:** The adapter (`GeminiLLMAdapter` in LIVE mode, `ReplayLLMAdapter` in REPLAY mode) extracts structured JSON:
   ```json
   {
     "intent": "refund_order",
     "entities": { "order_id": "ORD-101" }
   }
   ```
3. **Intent Validation:** `IntentValidator` validates the JSON against strict Pydantic schemas, confirming `intent == "refund_order"` and extracting the target `order_id`.
4. **Deterministic Plan Synthesis:** `OperationPlanner` queries the Mock Order API (`GET /v1/orders/ORD-101`) to retrieve order details (e.g., associated `payment_id: "PAY-101"`, `amount: 50.0`, `currency: "USD"`). It deterministically expands the intent into two strictly ordered operations:
   - **Step 1 (`op_1`):** `refund_payment` on payment gateway for `PAY-101`, amount `50.0`.
   - **Step 2 (`op_2`):** `update_order_status` on order system for `ORD-101`, status `"refunded"`.
5. **Atomic Ingestion Transaction:** In a single, short PostgreSQL transaction, the backend persists:
   - Root `Workflow` entity (`workflow_status = QUEUED`, `model_id = "google"|"replay"`).
   - Planned `Operation` records with unique `idempotency_key` and `external_reference`.
   - Initial `AuditEvent` (`workflow_created`).
   - `ClientIdempotency` record mapping the idempotency key.

---

### C. Worker Daemon, Lease Fencing & Recovery
The background worker daemon executes the job safely in the presence of crashes:

1. **Job Claiming:** Workers query `workflows` using `SELECT ... FOR UPDATE SKIP LOCKED` where `workflow_status == QUEUED` or `lease_expires_at < NOW()`.
2. **Optimistic Fencing (`lease_generation`):** Upon claiming, the worker increments `lease_generation` and sets `lease_owner` and a 15-second `lease_expires_at`. Every subsequent database write enforces:
   ```sql
   UPDATE workflows SET ... WHERE id = :id AND lease_generation = :expected_generation;
   ```
   If a zombie worker revives after a GC pause or network partition, its write fails immediately with a `FencingError`.
3. **Heartbeat Thread:** A dedicated background thread renews `lease_expires_at` every 5 seconds while execution proceeds.

---

### D. Operation Execution & Idempotency
Each operation is executed by `OperationExecutor`:
1. **Precondition Check:** Validates that preconditions are met (e.g., target payment exists).
2. **Attempt Dispatch:** Dispatches HTTP call with header `X-Idempotency-Key: <stable_key>`.
3. **Ambiguity Reconciliation:** If a network timeout or `504 Gateway Timeout` occurs:
   - The executor **does not blindly retry**.
   - It performs an idempotent status inquiry (`find_existing_effect`) using the stable key.
   - If the downstream system already committed the mutation, the attempt is marked `SUCCEEDED`.
   - If confirmed not present, a bounded retry is permitted.
4. **Claim Recording:** Before verification, the executor records an `AgentClaim` reflecting what the operation believes it achieved.

---

### E. Independent Verification & Claim Checking
After operations conclude, the decoupled `VerificationEngine` runs:
1. **Direct Oracle Readback:** The verifier completely bypasses the execution client, issuing independent `GET` requests directly to Mock Payment (`/v1/payments/{id}`) and Mock Order (`/v1/orders/{id}`).
2. **Postcondition Evaluation:** Confirms:
   - Payment status is `refunded` and refund record exists for exact amount.
   - Order status is `refunded`.
   - Mutation timestamp is strictly **greater than** the workflow creation timestamp (preventing attribution of pre-existing refunds).
3. **Deterministic Claim Checker:** `ClaimChecker` reconciles the `AgentClaim` against the recorded `VerificationResult`:
   - If claim is `SUCCEEDED` and verification is `VERIFIED` $\rightarrow$ Workflow transitions to `COMPLETED`.
   - If claim is `SUCCEEDED` but verification finds missing/incorrect state $\rightarrow$ Workflow transitions to `FAILED` (`verification_status = MISMATCH`).
   - If verification cannot reach external services $\rightarrow$ Workflow transitions to `NEEDS_ATTENTION` (`verification_status = UNRESOLVED`).

---

## 5. External Mock Services Design

OutcomeProof includes two dedicated mock services simulating third-party enterprise APIs:

| Mock Service | Default Port | Endpoints | State Storage | Fault Injection Capabilities |
| :--- | :---: | :--- | :--- | :--- |
| **Mock Payment Gateway** | `8010` | `/v1/payments`, `/v1/refunds` | In-memory dictionary | Dropped connection, 504 timeout, phantom success (returns 200 without saving) |
| **Mock Order Management** | `8011` | `/v1/orders/{id}` | In-memory dictionary | External 500 failure, network partition, latency injection |

*Note:* Because mock stores reside in memory, restarting the mock process resets them cleanly to initial seed fixtures (`ORD-101` in `paid` status, `PAY-101` with `50.0 USD`).
