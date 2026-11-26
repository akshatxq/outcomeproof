# OutcomeProof

**Evidence-Based Outcome Verification & Ambiguous Failure Recovery for Autonomous Agents**

---

## 1. Project Overview & Problem Statement

Autonomous AI agents executing real-world business actions face a fundamental distributed systems reliability dilemma:
* **The Agent Mirage:** LLM agents often hallucinate success from partial outputs or treat an `HTTP 200` gateway acknowledgment as proof of execution when downstream mutations actually failed.
* **Ambiguous Failures:** Network partitions, gateway timeouts (`HTTP 504`), and worker process crashes leave requests in an indeterminate state. Blind retries cause double refunds or duplicate side-effects.
* **Phantom Success:** A downstream service may return `HTTP 200` without committing the mutation (e.g. gateway bugs or unhandled asynchronous worker drops), leading naive workflows to claim false success.

**OutcomeProof** solves this using a hardened dual-engine lifecycle demonstrated via a canonical business task:
> **Canonical Demo Task:** *"Refund order ORD-101 and update its status to refunded."*
> 1. Execute refund on Payment Gateway.
> 2. Update order status to `refunded` in Order Management System.
> 3. Independently verify ground-truth state across both downstream services before marking completion.

---

## 2. Visual Application Walkthrough & Evidence

Below is the verified end-to-end execution of workflow `11fcc638-5869-4bf9-bee6-f6c7d18eced6` executed in `LIVE` mode against the development stack:

### A. Completed Workflow Overview
The dashboard confirms the extracted intent, prompt version, client idempotency key, and final `COMPLETED` status with real-time SSE connectivity.

![OutcomeProof completed workflow](docs/images/01-workflow-overview.png)

### B. Two-Step Operations Execution
The deterministic planner synthesizes two atomic operations (`refund_payment` and `update_order_status`). Both operations log execution attempts with stable, unique idempotency keys.

![Operations execution](docs/images/02-operations-execution.png)

### C. Independent Ground-Truth Verification
The decoupled verification engine bypasses execution client logs, issuing independent readback requests directly to external oracles. The ground-truth postconditions are validated against authoritative records.

![Independent verification](docs/images/03-independent-verification.png)

### D. Append-Only PostgreSQL Audit Trail
Every workflow transition, worker lease acquisition (`lease_generation`), execution attempt, and verification sweep is recorded immutably in PostgreSQL.

![Workflow audit trail](docs/images/04-audit-trail.png)

---

## 3. Architecture & Workflow Lifecycle

### Workflow Lifecycle State Machine

```text
[QUEUED]
   │
   ▼ (worker lease claimed with fencing token)
[RUNNING] ───(crash / timeout)───► [LEASE EXPIRED] ──► (stolen by recovery worker)
   │
   ├──► Execute Operations (Payment Refund, Order Status Update)
   │       └── Ambiguous error? -> Reconcile via status inquiry & idempotency keys
   │
   ├──► Verification Engine (Direct read from Mock Payment & Order Oracles)
   │       ├── Ground-truth matches intent? ──► [COMPLETED] (verification: VERIFIED)
   │       ├── Ground-truth missing/wrong?  ──► [FAILED]    (verification: MISMATCH)
   │       └── Ambiguity unresolved?       ──► [NEEDS_ATTENTION] (verification: UNRESOLVED)
   │
   └──► Report Synthesis (LLM receives only operational telemetry, NOT verifier verdicts)
```

### Three Strictly Orthogonal Status Dimensions
OutcomeProof maintains three strictly independent status dimensions across the system to prevent conflating execution outcomes with verification truth:

1. **`workflow_status` (Workflow Lifecycle):** `QUEUED`, `RUNNING`, `PAUSED`, `NEEDS_ATTENTION`, `COMPLETED`, `FAILED`. Tracks the top-level orchestration and worker lease state.
2. **`execution_status` (Low-Level Operation Outcome):** `PENDING`, `IN_PROGRESS`, `SUCCEEDED`, `FAILED`, `UNKNOWN`. Tracks API invocation attempts per operation.
3. **`verification_status` (Ground-Truth Readback Verdict):** `NOT_CHECKED`, `VERIFIED`, `MISMATCH`, `UNRESOLVED`. Evaluated independently by reading downstream service state.

### Critical Reliability Invariants
* **Durable Source of Truth:** PostgreSQL is the sole durable source of truth.
* **Execution != Verification:** A workflow is **never** marked `COMPLETED` based on `execution_status == SUCCEEDED` alone; it strictly requires `verification_status == VERIFIED`.
* **No Blind Retries:** If an operation attempt fails ambiguously, the engine queries the downstream service with the stable idempotency key before attempting any further side-effects.
* **Zero Pre-existing Attribution:** Verifiers check record timestamps to ensure pre-existing mutations are never falsely attributed to the current workflow.
* **Untrusted Report Synthesis:** The reporting synthesis layer never receives verification results and never has authority to transition workflow status.
* **No Exactly-Once Claims:** Networked services achieve at-least-once dispatch paired with idempotent consumers, lease fencing, and independent verification.

---

## 4. Technology Stack & Repository Map

* **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, Uvicorn, Psycopg 3.
* **Database:** PostgreSQL 16 (isolated `outcomeproof` dev DB and `outcomeproof_test` test DB on port `15432`).
* **Frontend:** React 18, Vite, TypeScript, Tailwind CSS, Lucide Icons, Server-Sent Events (SSE).
* **LLM Integration:** Google GenAI SDK (`google-genai`) with structured JSON extraction and deterministic offline `REPLAY` mode.
* **Testing:** Pytest (140 automated tests), Playwright E2E, Ruff (linter/formatter).

```text
outcomeproof/
├── backend/
│   ├── alembic.ini              # Alembic configuration
│   ├── pyproject.toml           # Backend package & dependencies definition
│   ├── app/
│   │   ├── api/                 # REST endpoints & SSE routes (/api/workflows)
│   │   ├── core/                # Settings, Pydantic models, domain error types
│   │   ├── db/                  # SQLAlchemy models, sessions, base
│   │   ├── execution/           # Operation executor & idempotency engine
│   │   ├── llm/                 # Gemini API adapter & deterministic replay client
│   │   ├── mock_services/       # In-memory Mock Payment (8010) & Order (8011) APIs
│   │   ├── recovery/            # Runner, crash failpoints, recovery daemon
│   │   ├── verification/        # Independent verification engine & claims checker
│   │   └── workers/             # Polling daemon, lease fencing, queue processor
│   ├── migrations/              # Alembic database revisions
│   └── tests/                   # Unit, integration, recovery & concurrency tests
├── frontend/                    # Vite + React + Tailwind dashboard & Playwright specs
├── docs/                        # Complete technical documentation & architecture specs
│   ├── architecture.md          # In-depth system design & state machine specification
│   ├── diagrams/                # Standalone Mermaid architecture diagrams
│   ├── testing/                 # Comprehensive test verification report
│   ├── demo/                    # Step-by-step founder demonstration script
│   ├── technical/               # Deep-dive implementation guide & known limitations
│   └── presentation/            # Pre-flight meeting checklist & 10-minute roadmap
├── scripts/
│   ├── init_db.sql              # Auto-provisions test database in PostgreSQL
│   └── run_dev.sh               # Orchestrates local development stack & process cleanup
├── docker-compose.yml           # PostgreSQL 16 container definition
└── AGENTS.md                    # Core engineering instructions & invariants
```

---

## 5. macOS Prerequisites

* **macOS:** 13+ (Apple Silicon or Intel)
* **Python:** 3.12 (`python3 --version`)
* **Node.js & npm:** Node 18+ and npm 9+ (`node -v`, `npm -v`)
* **Docker & Docker Compose:** Docker Desktop running (`docker compose version`)

---

## 6. Step-by-Step Setup Guide

### 1. Clone & Set Up Python Virtual Environment

```bash
git clone https://github.com/akshatxq/outcomeproof.git
cd outcomeproof

# Create and activate Python 3.12 virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install backend package and development dependencies
pip install --upgrade pip
pip install -e backend
```

### 2. Configure Environment Variables

```bash
cp .env.example .env
```

Ensure `.env` contains:
```ini
ENVIRONMENT=development
LOG_LEVEL=INFO

# Application and Test Databases (Port 15432)
DATABASE_URL=postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof
TEST_DATABASE_URL=postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof_test

# Mock Services
MOCK_PAYMENT_URL=http://localhost:8010
MOCK_ORDER_URL=http://localhost:8011
ENABLE_MOCK_TEST_ENDPOINTS=false

# LLM Provider Configuration
# Set to 'REPLAY' for offline deterministic testing without an API key
DEFAULT_EXECUTION_MODE=REPLAY
# GEMINI_API_KEY=your_key_here
GEMINI_MODEL_ID=gemini-3.5-flash-lite

# Security
SECRET_KEY=dev_insecure_secret_key_change_in_production
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

> **Note:** Never commit `.env` or valid API keys to version control.

### 3. Start PostgreSQL with Docker

```bash
# Launch PostgreSQL container on 127.0.0.1:15432
docker compose up -d postgres

# Check container health status
docker compose ps
```
The container automatically initializes the `outcomeproof` development database and executes `scripts/init_db.sql` to provision `outcomeproof_test` with proper privileges.

### 4. Run Database Migrations

```bash
cd backend
alembic upgrade head
cd ..
```

### 5. Install Frontend Dependencies

```bash
cd frontend
npm install
# Install Playwright browser binaries
npx playwright install chromium
cd ..
```

---

## 7. Running the Stack

To run all 5 services simultaneously (Mock Payment, Mock Order, Backend API, Worker Daemon, Frontend) with unified logging and graceful signal handling:

```bash
bash scripts/run_dev.sh
```

### Service Map:
| Service | URL / Port | Description |
| :--- | :--- | :--- |
| **Frontend UI** | `http://127.0.0.1:5173` | React Dashboard & Live SSE Feed |
| **Backend API** | `http://127.0.0.1:8000` | REST API (`/api/workflows`, `GET /api/workflows/{id}/events`) |
| **Mock Payment API** | `http://127.0.0.1:8010` | Simulates payment gateway with fault injection |
| **Mock Order API** | `http://127.0.0.1:8011` | Simulates e-commerce order management system |
| **Worker Daemon** | Background process | Continuous polling, lease management, execution & verification |

To stop the entire stack, press `Ctrl+C` in the terminal running `run_dev.sh`. The trap handler cleanly terminates all child processes.

---

## 8. Running Tests & Quality Checks

### Backend Test Suite (Pytest)
Integration and recovery tests execute against the isolated `outcomeproof_test` database:
```bash
cd backend
pytest -v
cd ..
```
*Result: 140 passed across unit, integration, recovery, and multiprocess suites.*

### Code Formatting & Linting (Ruff)
```bash
# Verify formatting
ruff format --check backend

# Check lint rules
ruff check backend
```

### Frontend E2E Suite (Playwright)
The Playwright E2E tests run against an isolated stack with mock fault injection enabled:
```bash
cd frontend
npx playwright test
cd ..
```

---

## 9. Comprehensive Documentation Index

Detailed architectural specifications, verification reports, and demonstration materials are maintained under [`docs/`](docs/):

* **[Architecture & System Design](docs/architecture.md):** Deep dive into the dual-engine lifecycle, optimistic lease fencing (`lease_generation`), 3 status dimensions, and Mermaid architecture diagrams.
* **[Test Verification Report](docs/testing/test-report.md):** Full breakdown and verified test results for the 140 backend test cases, crash recovery failpoints, and Playwright E2E specs.
* **[Founder Demonstration Script](docs/demo/demo-script.md):** Step-by-step walkthrough, canonical prompt instructions, and technical narrative for a 10-minute presentation.
* **[Technical Implementation Guide](docs/technical/implementation-guide.md):** Architectural rationale, why LLMs cannot be trusted with verification, distributed systems trade-offs, and interview Q&A.
* **[Known Limitations & Scope](docs/technical/known-limitations.md):** Explicit boundaries between implemented engine capabilities, demonstrated scenarios, and simulated mock services.
* **[Founder Meeting Checklist](docs/presentation/founder-meeting-checklist.md):** 15-minute pre-flight technical checklist and demonstration roadmap.

---

## 10. Interactive Verification Scenarios

The dashboard (`http://localhost:5173`) demonstrates four core verification scenarios:

1. **Happy Path (Normal Refund):**
   * Action: Refund order ORD-101 and update its status to refunded.
   * Result: Both operations succeed (`execution_status == SUCCEEDED`). Independent verifier confirms records against mock stores. Workflow transitions to `COMPLETED` with `verification_status == VERIFIED`.

2. **Lost Gateway Response (Ambiguous Timeout):**
   * Action: Payment gateway executes the refund but drops the connection before returning HTTP 200.
   * Recovery: Engine catches connection failure, uses stable idempotency key to perform inquiry, reconciles success without duplicate refund, updates order status, and completes verification.

3. **Phantom Success:**
   * Action: Downstream payment mock returns HTTP 200 "Success", but fails to write the refund to internal records.
   * Verification: Independent verifier detects missing ledger record, sets `verification_status == MISMATCH`, overrides optimistic report, and terminates workflow in `FAILED`.

4. **Partial Failure & Manual Resume:**
   * Action: Refund operation on payment gateway succeeds, but order status update fails due to an external error.
   * Recovery: Workflow transitions to `NEEDS_ATTENTION`. Once external order service recovers, operator clicks "Resume". Engine resumes, executes the order status update without re-executing or repeating the refund, and finishes verification.

---

## 11. Security Boundaries & Known Limitations

* **Database Isolation:** PostgreSQL is required for concurrency, lease fencing, and crash recovery. Tests strictly target `outcomeproof_test`; development runs against `outcomeproof`.
* **In-Memory Mock State:** Mock Payment (8010) and Mock Order (8011) APIs store transactions in process memory. Restarting either mock service resets its store to clean seed state.
* **Execution Modes:**
  * `REPLAY` (Default): Uses deterministic pre-recorded golden traces for unit/E2E testing without external network or API keys.
  * `LIVE`: Connects directly to Google Gemini API (`GEMINI_API_KEY` required).
* **Fencing Scope:** Database fencing tokens protect state machine updates in PostgreSQL against zombie workers. They do not prevent external HTTP calls already dispatched over the network.
* **Scope Limits:** OutcomeProof is an educational and architectural reference implementation. It does not include user authentication (OAuth/JWT), multi-tenant RBAC, real banking/Stripe integrations, or distributed Redis caching.
