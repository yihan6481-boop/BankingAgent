# ADR 0003 · Preview-bound payment execution and idempotency

**Status** · Implemented

## Context

A transfer or invoice payment can be prepared in conversation and confirmed later. Between those actions, the amount, payee, task revision, or active session may change. Duplicate requests and ambiguous database outcomes also need defined behavior.

## Decision

- Let dialogue prepare drafts and payment previews. Require the authenticated confirmation request to match the owned dialogue task, active task, current revision, and preview ID. The lifecycle binding checks the original action, execution digest, and business key. A change can invalidate the old preview and require a fresh confirmation. Pending TOTP blocks the TOTP path. The Compose demo uses the mobile payment verification flow, which can require a PIN, gesture, or SMS according to policy. [Confirmation handler](../../backend/api/dialogue.py) · [Lifecycle state machine](../../backend/lifecycle/service.py) · [Mobile challenges](../../backend/api/mobile.py)
- Use owner-scoped business keys for execution and store the resulting order and lifecycle receipt. The document pipeline also records client request IDs with canonical payload hashes so repeated preparation requests can restore an existing resource and conflicting inputs can be rejected. [Request idempotency](../../backend/payments/service.py) · [Document preparation](../../backend/payments/prepare.py) · [Transfer schema](../../backend/storage/sql/0002_transfer_slice.sql)
- Use transaction checks and immutable evidence triggers to protect committed orders, transactions, and receipts. Reconcile uncertain outcomes from durable records. A turn that still cannot establish its outcome moves to manual handling and blocks blind replay. [Lifecycle reconciliation](../../backend/lifecycle/service.py) · [Immutable transfer evidence](../../backend/storage/sql/0002_transfer_slice.sql)

## Consequences

The UI needs to preserve revision and preview identifiers and let the user review a fresh preview after an edit. Request replay and execution replay are checked at different layers. The integration suite checks invalidation after an amount change, the original order on idempotent replay, no automatic retry on a commit-unknown outcome, ledger tampering rejection, and late integrity-check rollback. [Financial transaction integration tests](../../tests/integration/test_financial_transactions.py) · [SSE transfer preview test](../../tests/integration/test_streaming_e2e.py)
