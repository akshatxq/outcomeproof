# OutcomeProof Founder Meeting Presentation Checklist

**Event:** Technical Demonstration for Founder of Latent Flux AI  
**Focus:** Reliability, Verifiability, Distributed Systems Rigor

---

## 1. T-Minus 15 Minutes: Pre-Flight Technical Checklist

- [ ] **Docker PostgreSQL Container Active:**
  ```bash
  docker compose ps
  # Should show outcomeproof-postgres healthy on 127.0.0.1:15432
  ```
- [ ] **All 5 Application Services Running:**
  - [ ] Port `8000` (Backend API): `curl -s http://127.0.0.1:8000/health` $\rightarrow$ `{"status":"ok"}`
  - [ ] Port `8010` (Mock Payment): `curl -s http://127.0.0.1:8010/health` $\rightarrow$ `{"status":"ok"}`
  - [ ] Port `8011` (Mock Order): `curl -s http://127.0.0.1:8011/health` $\rightarrow$ `{"status":"ok"}`
  - [ ] Port `5173` (Vite Frontend): Open [http://127.0.0.1:5173](http://127.0.0.1:5173) in browser
  - [ ] Worker Daemon process running in background
- [ ] **Mock Order Seed State Verified:**
  ```bash
  curl -s http://127.0.0.1:8011/v1/orders/ORD-101
  # Expected: "status": "paid" (ready to be refunded)
  ```
- [ ] **Browser Tabs Ready:**
  - Tab 1: [http://127.0.0.1:5173](http://127.0.0.1:5173) (OutcomeProof Dashboard)
  - Tab 2: [http://127.0.0.1:8011/v1/orders/ORD-101](http://127.0.0.1:8011/v1/orders/ORD-101) (Mock Order JSON)
  - Tab 3: [http://127.0.0.1:8010/v1/payments](http://127.0.0.1:8010/v1/payments) (Mock Payments JSON)

---

## 2. Execution Mode Decision Matrix

| Scenario | Configuration in `.env` | What to Say / Show |
| :--- | :--- | :--- |
| **Primary Plan (LIVE Gemini)** | `DEFAULT_EXECUTION_MODE=LIVE`<br>`GEMINI_API_KEY=<valid_key>` | Shows real outbound calls to Google Gemini (`gemini-3.5-flash-lite`). Badge displays `LIVE · Gemini`. |
| **Fallback Plan (Offline / No Key)** | `DEFAULT_EXECUTION_MODE=REPLAY` | Zero external network required. Uses deterministic pre-recorded golden traces. Badge displays `REPLAY · Deterministic`. |

---

## 3. Presentation Narrative Arc (10-Minute Roadmap)

```
[0:00 - 2:00] THE PROBLEM
  └─ "The Agent Mirage": LLMs assume HTTP 200 = business success.
  └─ Ambiguous timeouts cause duplicate refunds or orphaned mutations.

[2:00 - 4:00] THE ARCHITECTURAL THESIS
  └─ Three orthogonal status dimensions: Workflow != Execution != Verification.
  └─ Deterministic code controls policy; LLM only extracts intent.
  └─ PostgreSQL as the durable source of truth.

[4:00 - 7:00] LIVE DEMONSTRATION
  └─ Enter: "Refund order ORD-101 and update its status to refunded."
  └─ Observe real-time SSE stream updates.
  └─ Show Operation 1 (Refund) and Operation 2 (Status update) SUCCEEDED.
  └─ Highlight that the workflow waits for Independent Verification before completing.

[7:00 - 9:00] EVIDENCE & VERIFICATION PROOF
  └─ Open Verification Results table: show direct readback from payment & order oracles.
  └─ Highlight the Timestamp Invariant (rejects pre-existing refunds).
  └─ Show append-only Audit Ledger (9 sequential lifecycle events).

[9:00 - 10:00] WRAP-UP & QUESTIONS
  └─ Explain crash recovery failpoints and fencing tokens.
  └─ Take founder questions.
```

---

## 4. Key Metrics & Talking Points Cheat Sheet

- **140 Automated Backend Tests:** Covering unit, integration, crash recovery, and multi-process suites.
- **4 Automated Playwright E2E Tests:** Validating frontend user journeys and SSE reactivity.
- **7 Simulated Crash Failpoints:** Proving recovery across payment drops, order failures, and worker kills.
- **15-Second Lease / 5-Second Heartbeat:** Guarantees timely failover with zero zombie worker write collisions.
- **Stable Idempotency:** SHA-256 client request hash + deterministic step keys prevent duplicate charges.
