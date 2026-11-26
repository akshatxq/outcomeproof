# OutcomeProof

**Evidence-Based Outcome Verification & Ambiguous Failure Recovery for Autonomous Agents**

---

## 1. Project Overview & Problem Statement

Autonomous AI agents executing real-world business actions face a fundamental distributed systems reliability dilemma:
* **The Agent Mirage:** LLM agents often hallucinate success from partial outputs or treat an HTTP 200 / gateway acknowledgement as proof of execution when downstream mutations actually failed.
* **Ambiguous Failures:** Network partitions, gateway timeouts (504), and worker process crashes leave requests in an indeterminate state. Blind retries cause double refunds or duplicate side-effects.
* **Phantom Success:** A downstream service may return HTTP 200 without executing the side-effect (e.g. mock or gateway bug), causing naive workflows to claim success.

**OutcomeProof** solves this using a hardened dual-engine lifecycle demonstrated via the canonical business task:
> **Canonical Demo Task:** *"Refund order ORD-101 and update its status to refunded."*
> 1. Execute refund on Payment Gateway.
> 2. Update order status to `refunded` in Order Management System.
> 3. Independently verify ground-truth state across both downstream services.

---

## Application Preview

### Completed Workflow

![OutcomeProof completed workflow](docs/images/01-workflow-overview.png)

### Execution and Verification

![Operations execution](docs/images/02-operations-execution.png)

![Independent verification](docs/images/03-independent-verification.png)

### Audit Trail

![Workflow audit trail](docs/images/04-audit-trail.png)



## 2. Architecture & Workflow Lifecycle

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

### Three Separate Status Dimensions
OutcomeProof maintains three strictly independent status dimensions across the system:
1. **`workflow_status` (Workflow Lifecycle):** `QUEUED`, `RUNNING`, `PAUSED`, `NEEDS_ATTENTION`, `COMPLETED`, `FAILED`. Tracks the top-level orchestration and worker lease state.
2. **`execution_status` (Low-Level Operation Outcome):** `PENDING`, `IN_PROGRESS`, `SUCCEEDED`, `FAILED`, `UNKNOWN`. Tracks API invocation attempts per operation.
3. **`verification_status` (Ground-Truth Readback Verdict):** `NOT_CHECKED`, `VERIFIED`, `MISMATCH`, `UNRESOLVED`. Evaluated independently by reading downstream service state.

### Critical Reliability Invariants
* **Durable Source of Truth:** PostgreSQL is the sole durable source of truth.
* **Execution != Verification:** A workflow is never marked `COMPLETED` based on `execution_status == SUCCEEDED` alone; it requires `verification_status == VERIFIED`.
* **No Blind Retries:** If an operation attempt fails ambiguously, the engine queries the downstream service with the stable idempotency key before attempting any further side-effects.
* **Zero Pre-existing Attribution:** Verifiers never attribute a refund or order status update timestamped prior to workflow submission to the current workflow.
* **Untrusted Report LLM:** The report synthesis LLM never receives verification results and never determines workflow status.
* **No Exactly-Once Claims:** Networked services achieve at-least-once execution paired with idempotent consumers and independent verification.

---

## 3. Technology Stack & Repository Structure

* **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, Uvicorn, Psycopg 3.
* **Database:** PostgreSQL 16 (isolated `outcomeproof` dev DB and `outcomeproof_test` test DB).
* **Frontend:** React 18, Vite, TypeScript, Tailwind CSS, Lucide Icons, Server-Sent Events (SSE).
* **AI / LLM:** Google Gemini API (`google-genai` SDK) with deterministic `REPLAY` fallback mode for testing.
* **Testing:** Pytest (AsyncIO, AnyIO), Playwright E2E, Ruff (linter/formatter).

```text
outcomeproof/
├── backend/
│   ├── alembic.ini              # Alembic configuration
│   ├── pyproject.toml           # Backend package & dependencies definition
│   ├── app/
│   │   ├── api/                 # REST endpoints & SSE routes (/api/workflows)
│   │   ├── core/                # Settings, Pydantic models, error types
│   │   ├── db/                  # SQLAlchemy models, sessions, base
│   │   ├── execution/           # Operation executor & idempotency engine
│   │   ├── llm/                 # Gemini API integration & replay client
│   │   ├── mock_services/       # In-memory Mock Payment (8010) & Order (8011) APIs
│   │   ├── recovery/            # Runner, crash failpoints, recovery daemon
│   │   ├── verification/        # Independent verification engine & claims checker
│   │   └── workers/             # Polling daemon, lease fencing, queue processor
│   ├── migrations/              # Alembic database revisions
│   └── tests/                   # Unit, integration, recovery & concurrency tests
├── frontend/                    # Vite + React + Tailwind dashboard & Playwright specs
├── scripts/
│   ├── init_db.sql              # Auto-provisions outcomeproof_test in Docker
│   └── run_dev.sh               # Orchestrates local development stack & traps
├── docker-compose.yml           # PostgreSQL 16 container definition
└── AGENTS.md                    # Core engineering instructions & invariants
```

---

## 4. macOS Prerequisites

* **macOS:** 13+ (Apple Silicon or Intel)
* **Python:** 3.12 (`python3 --version`)
* **Node.js & npm:** Node 18+ and npm 9+ (`node -v`, `npm -v`)
* **Docker & Docker Compose:** Docker Desktop running (`docker compose version`)

---

## 5. Step-by-Step Setup Guide

### 1. Clone & Set Up Python Virtual Environment

```bash
git clone <repo-url> outcomeproof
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

> **Note:** Never commit `.env` or valid secrets to version control.

### 3. Start PostgreSQL with Docker

```bash
# Launch PostgreSQL container on 127.0.0.1:15432
docker compose up -d postgres

# Check container health status
docker compose ps
```
The container automatically initializes the `outcomeproof` application database and executes `scripts/init_db.sql` to create `outcomeproof_test` with proper privileges.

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

## 6. Running the Stack

To run all 5 services simultaneously (Mock Payment, Mock Order, Backend API, Worker Daemon, Frontend) with unified logging and graceful shutdown:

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

To stop the entire stack, press `Ctrl+C` in the terminal running `run_dev.sh`. The script trap gracefully terminates all child processes.

---

## 7. Running Tests & Quality Checks

### Backend Test Suite (Pytest)
Integration and recovery tests use the isolated `outcomeproof_test` PostgreSQL database.
```bash
# Run all unit, integration, and recovery tests
cd backend
pytest -v
cd ..
```

### Code Formatting & Linting (Ruff)
```bash
# Check lint rules
ruff check backend

# Verify formatting
ruff format --check backend
```

### Frontend E2E Suite (Playwright)
The Playwright E2E tests run against an isolated stack with mock fault injection enabled.
```bash
cd frontend
npx playwright test
cd ..
```

---

## 8. Documentation Index

Comprehensive technical documentation, audit reports, and demonstration guides are organized in the `docs/` directory:

* **Architecture & System Design:** [`docs/architecture.md`](docs/architecture.md) — Dual-engine lifecycle, component breakdown, state machines, and Mermaid architecture diagrams.
* **Test Verification Report:** [`docs/testing/test-report.md`](docs/testing/test-report.md) — Results and analysis across 140 backend tests, Playwright E2E suite, static checks, and coverage notes.
* **Founder Demonstration Script:** [`docs/demo/demo-script.md`](docs/demo/demo-script.md) — Step-by-step walkthrough, canonical prompt instructions, and talking points for executive technical demos.
* **Technical Implementation Guide:** [`docs/technical/implementation-guide.md`](docs/technical/implementation-guide.md) — Deep dive into distributed reliability invariants, CAS lease fencing, and interview Q&A.
* **Known Limitations & Scope:** [`docs/technical/known-limitations.md`](docs/technical/known-limitations.md) — Transparent inventory of implemented, demonstrated, mocked, and deferred components.
* **Founder Meeting Checklist:** [`docs/presentation/founder-meeting-checklist.md`](docs/presentation/founder-meeting-checklist.md) — Pre-flight sanity checks and 10-minute presentation narrative roadmap.

---

## 9. Interactive Demo Scenarios

The dashboard (`http://localhost:5173`) exposes four core verification scenarios:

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

## 10. Security Boundaries & Known Limitations

* **Database Isolation:** PostgreSQL is required for concurrency, lease fencing, and crash recovery. Tests strictly target `outcomeproof_test`; development runs against `outcomeproof`.
* **In-Memory Mock State:** Mock Payment (8010) and Mock Order (8011) APIs store transactions in process memory. Restarting either mock service resets its store to clean seed state.
* **Gemini Execution Modes:**
  * `REPLAY` (Default): Uses deterministic pre-recorded golden traces for unit/E2E testing without external network or API keys.
  * `LIVE`: Connects directly to Google Gemini API (`GEMINI_API_KEY` required).
* **Fencing Scope:** Database fencing tokens protect state machine updates in PostgreSQL against zombie workers. They do not prevent external HTTP calls already dispatched over the network.
* **Scope Limits:** OutcomeProof is an educational and architectural reference implementation. It does not include user authentication (OAuth/JWT), multi-tenant RBAC, real banking/Stripe integrations, or distributed Redis caching.
