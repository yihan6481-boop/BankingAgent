# BankingAgent

BankingAgent is a full-stack demo for conversational banking. It supports account and bill queries, transfer and invoice preparation, and task tracking. The competition prototype proved the workflows. The refactor brought those workflows behind tenant-scoped APIs, reduced the tool schemas sent with each model request, and moved authorization and financial execution into explicit server-side steps. Accounts, money, and SMS in the Compose demo are synthetic.

## Architecture

```mermaid
flowchart LR
    UI["Unified React UI<br/>Chat, banking views, and confirmation"]
    API["FastAPI lifespan<br/>Opaque bearer auth and /api/me/*"]
    Router["Dynamic six-pack router<br/>Read / proposal / execution boundaries"]
    Model["Mock or OpenAI-compatible LLM"]
    Stream["asyncio.Queue → SSE<br/>Grounded read deltas"]
    Confirm["Server preview + confirmation<br/>Policy-selected verification"]
    DB["PostgreSQL 17<br/>86 RLS tables + immutable ledger triggers"]
    UI --> API --> Router
    Router <--> Model
    Router --> Stream --> UI
    Router --> DB
    UI -->|Confirm preview| API --> Confirm --> DB
```

| Engineering change | What the repository demonstrates |
| --- | --- |
| Dynamic tool routing | **45,556 B** supplied legacy flat-catalog reference → **5,174 B average / 5,992 B max** across 24 routing cases in all six packs. Average reduction **88.64%**. Primary domain plus expected tool matched **21/24**. [Eval report](eval/REPORT.md) |
| Tenant-scoped auth | Random opaque bearer tokens, SHA-256 hashes in PostgreSQL, session expiry and revocation checks, and principal-scoped `/api/me/*` routes. The PG17 integration suite asserts **86** RLS tables and checks isolation with the restricted runtime role. [Auth and RLS ADR](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md) |
| Payment integrity | Dialogue prepares a versioned preview. Confirmation binds the active task, revision, preview and required verification before execution. Owner-scoped idempotency, transaction receipts, and immutable ledger triggers protect retries and audit history. [Payment execution ADR](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md) |
| Live reads | A worker sends events into an `asyncio.Queue` and FastAPI streams them as SSE with zero polling for dialogue output. Grounded deltas reached the benchmark consumer while the turn was still running in **10/10** read cases. [Streaming endpoint](backend/api/dialogue.py) · [Eval report](eval/REPORT.md) |
| Test pyramid | **72 unit tests** passed with warnings treated as errors. The PG17 integration tier covers isolation, transaction replay and rollback, and SSE over loopback HTTP. The **56-case** mock benchmark recorded **0 breaches across 14 synthetic injection cases** and retained history in **8/8** conversations. [Unit tests](tests/unit) · [Integration tests](tests/integration) · [Eval report](eval/REPORT.md) |

## Quickstart

```bash
docker compose up -d --build
```

Once the backend is healthy, open **http://127.0.0.1:8000/** and sign in with `demo_alice`, `demo_bob`, or `demo_charlie`. All three use the synthetic demo password `Demo#2026`. Try `今天星期几？` for a streamed read or `准备转账 card:901 recipient:901 金额10元` as Alice for a transfer preview. The demo SMS inbox is at **http://127.0.0.1:8022/**. Seeded verification details are in [tools/seed_demo.py](tools/seed_demo.py).

Compose defaults to `LLM_PROVIDER=mock` and works without a model key. To use a live provider, set these in the Compose environment and rerun the same start command. Use the model and base URL supplied by your provider.

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=<provider-key>
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4.1-mini
```

For DeepSeek, use `OPENAI_BASE_URL=https://api.deepseek.com` and your configured DeepSeek model ID. Set `LLM_PROVIDER=mock` to switch back. [Compose configuration](docker-compose.yml) · [Provider adapter](backend/dialogue/provider.py)

## Develop and verify

Python 3.11+ from the repository root

```bash
python -m pip install -r requirements.txt pytest ruff
python -m ruff check backend tools tests eval
python -m ruff format --check backend tools tests eval
python -m pytest tests/unit -v -W error
python eval/run_eval.py --mode mock --dataset eval/dataset.jsonl --output eval/REPORT.md
```

For frontend development, run `npm ci` and `npm run dev` in `frontend/` with the backend on port 8000. Vite serves `/ui/` on port 5173 and proxies `/api`. Use `npm run build` for the static UI. For a provisioned local PG17 environment, `python tools/run_integrated.py` starts the local stack. [Vite config](frontend/vite.config.ts) · [Local launcher](tools/run_integrated.py)

To run PostgreSQL integration tests, configure `TEST_DATABASE_URL` for a disposable PG17 server with pgvector and an account that can provision test databases and roles. Run `python -m pytest tests/integration -v`. [Integration fixture](tests/integration/conftest.py)

To exercise the provider adapter with live model calls, export the provider variables in your shell and run `python eval/run_eval.py --mode openai --output eval/REPORT.openai.md`. The benchmark sends synthetic dialogue and credential markers to the configured provider and uses the repository's paid-call budget. The included report measures in-process Mock LLM SSE latency. [Benchmark runner](eval/run_eval.py) · [Eval report](eval/REPORT.md)

## Design records

- [ADR 0001 · Opaque session tokens and RLS isolation](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md)
- [ADR 0002 · Dynamic tool routing and tiered guardrails](docs/adr/0002-dynamic-tool-routing-and-tiered-guardrails.md)
- [ADR 0003 · Preview-bound payment execution and idempotency](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md)
- [Resume highlights and interview notes](docs/RESUME_HIGHLIGHTS.md)
- [Competition review guide](docs/REVIEW_GUIDE.md)
