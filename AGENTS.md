# OutcomeProof — Engineering Instructions

## Source of truth
- Read docs/architecture.docx before implementation.
- The approved architecture is the implementation baseline.
- Do not silently change architecture or invent requirements.
- If a requirement is ambiguous, explain the ambiguity and ask.

## Engineering standards
- Write readable, maintainable, production-quality Python and TypeScript.
- Prefer simple, explicit implementations over unnecessary abstractions.
- Use type hints and meaningful error handling.
- Do not add dependencies without explaining why.
- Keep functions focused and names descriptive.
- Never hide errors with broad exception handling.

## Critical reliability invariants
- PostgreSQL is the durable source of truth.
- Never mark a workflow COMPLETED without final independent verification.
- HTTP 200 is not proof that a side effect occurred.
- Never blindly retry an ambiguous side-effecting request.
- Preserve stable idempotency keys across retries.
- Never attribute a pre-existing refund to the current workflow.
- Keep execution and verification statuses separate.
- Fencing protects database writes, not external API calls.
- The report LLM must never receive verifier results.
- The report LLM must never determine final workflow status.
- Use deterministic code for policy, reconciliation and verification.
- Never claim exactly-once execution across independent services.

## Testing standards
- Write tests alongside implementation.
- Test failure paths and boundary conditions.
- Use fake/replay LLM clients in deterministic tests.
- Use the independent mock-service oracle in recovery tests.
- Never weaken or delete tests just to make implementation pass.
- Run relevant tests after every meaningful change.
- Report exact test results; never claim tests passed without running them.

## Working method
- Before coding, explain the approach and affected files.
- Implement one small, reviewable unit at a time.
- Do not rewrite unrelated files.
- Do not change public interfaces without approval.
- Explain important design decisions and trade-offs.
- Ask before major architectural changes.
- After implementation, summarize changed files, tests run, results and limitations.
- Teach me the important implementation details so I can explain them in an interview.
- Never proceed with a large implementation without my approval.
