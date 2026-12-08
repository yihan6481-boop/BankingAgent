# ADR 0002 · Dynamic tool routing and tiered guardrails

**Status** · Implemented

## Context

A flat tool catalog consumes prompt space on every generation request. Short follow-ups often omit the original subject. Read answers should start streaming early, and write proposals need request review and an explicit execution boundary.

## Decision

- Partition enabled tools into `core_account`, `bill_analytics`, `transfer_payment`, `wealth_cards_subs`, `workflow_tasks`, and `safety_optional`. Prioritize tools from matched intents, look back to completed turns for ambiguous follow-ups, and cap each compact UTF-8 schema payload below 6,000 B. Preserve the selected recent history in model context within its byte envelope. [Router](../../backend/dialogue/tool_router.py) · [Context assembly](../../backend/dialogue/context.py)
- Validate called tools against the offered set and their argument schemas. Ordinary reads skip the independent intent review. Applicable state-changing proposals receive semantic review in addition to schema and literal checks. The active preview and protected confirmation route govern execution. [Dialogue loop](../../backend/dialogue/loop.py) · [Intent review](../../backend/dialogue/intent_review.py) · [Confirmation handler](../../backend/api/dialogue.py)
- Stream reviewed read text through FastAPI SSE. The worker publishes events via a thread-safe callback to an `asyncio.Queue`. Incremental read text is released while it matches the server-grounded prefix, with grounding and completion reported as separate events. Idle keepalives also recheck the session. [SSE endpoint](../../backend/api/dialogue.py) · [Read grounding](../../backend/dialogue/read_grounding.py)

## Consequences

Across 24 benchmark routing cases, the mean was 5,174 B and the maximum was 5,992 B. The average reduction was 88.64% against the supplied 45,556 B flat-catalog reference. Primary domain and expected tool matched 21/24. The three misses cover transfer recovery wording, a paraphrased lost-card request, and a task note mentioning an invoice. A byte cap is measurable on each request, while routing relevance remains sensitive to phrasing, competing domains, and enabled features. [Eval report](../../eval/REPORT.md)

The mock benchmark observed live deltas in 10/10 reads and preserved the expected history in 8/8 conversations. The PostgreSQL integration suite exercises streaming over loopback HTTP and checks that a read turn remains in progress in the database when the first delta reaches the client. [Eval report](../../eval/REPORT.md) · [SSE integration tests](../../tests/integration/test_streaming_e2e.py)
