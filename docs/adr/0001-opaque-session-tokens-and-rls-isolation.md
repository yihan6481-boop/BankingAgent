# ADR 0001 · Opaque session tokens and RLS isolation

**Status** · Implemented

## Context

BankingAgent needs to resolve the caller consistently across dialogue, accounts, tasks, and mobile verification. A tenant boundary enforced only by endpoint filters depends on every query and join carrying the correct owner predicate. Browser credentials also need server-side expiry and immediate revocation.

## Decision

- Issue a random bearer token at login and persist its SHA-256 digest in `pg02.auth_sessions`. Keep the internal session identifier separate. The indexed digest lookup also retrieves the principal and credential status required by authentication. [Token issuance](../../backend/storage/pg02_identity.py) · [Digest lookup and migration](../../backend/storage/sql/0031_opaque_session_tokens.sql)
- Resolve the authenticated principal in FastAPI and derive owner context from the server-verified session. Authenticated `/api/me/*` handlers use that context. Logout revokes the session and discards its runtime state. [API dependencies](../../backend/api/auth.py) · [Verified context](../../backend/storage/pg02.py)
- Run normal application queries as the restricted runtime role. Set `banking.owner_id` transaction-locally and use PostgreSQL RLS policies to enforce row ownership. A privileged migration role manages the schema. Runtime role checks and policies protect against accidental unscoped access. [Runtime role and transaction scope](../../backend/storage/postgres.py) · [Core policies](../../backend/storage/sql/0001_core.sql)

## Consequences

Bearer verification depends on a session lookup and database availability. Token storage and transport still matter because a live bearer grants the holder access until expiry or revocation. RLS protects the application role inside its verified owner context. Keeping privileged connections out of normal request handling and deriving that context from authentication are part of the same boundary.

The PG17 suite asserts 86 RLS tables, checks tenant visibility and permitted cross-tenant write attempts, inspects policy predicates for unpopulated tables, and checks immediate token revocation. A separate HTTP SSE test checks that a different tenant receives 404 for another tenant's dialogue. [Tenant security integration tests](../../tests/integration/test_tenant_security.py) · [SSE integration tests](../../tests/integration/test_streaming_e2e.py)
