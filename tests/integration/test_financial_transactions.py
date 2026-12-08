"""Use real task confirmations, then inspect their durable evidence."""

import psycopg
import pytest

from conftest import checked, login, verify_payment
from storage import pg02
from storage.postgres import connect
from tools.seed_demo import TENANTS

ALICE = TENANTS[0]


def prepare(api, headers, *, tool="transfer_money", amount="10", holding=None):
    domain = "transfer" if holding is None else "wealth"
    args = (
        dict(from_card_id=ALICE.number, recipient_id=ALICE.number, amount=amount)
        if holding is None
        else dict(holding_id=holding, amount=amount)
    )
    plan = {
        "contract": {
            "contract_version": "1.0",
            "goal": "Confirm the demo operation",
            "domains": [domain],
            "requested_tools": [tool],
        },
        "steps": [
            dict(step_id="operation", purpose="Demo operation", tool_name=tool, arguments=args)
        ],
    }
    return checked(api.post("/api/me/tasks", headers=headers, json={"plan": plan}))


def task_id(task):
    return task["task"]["task"]["task_id"]


def confirmation(task):
    preview = task["preview"]
    return dict(
        revision=task["task"]["revision"],
        preview_id=preview["preview_id"],
        text=preview["confirmation_phrase"] or "确认",
    )


def confirm(api, headers, task, body=None):
    return api.post(
        f"/api/me/ui/tasks/{task_id(task)}/confirm",
        headers=headers,
        json=confirmation(task) if body is None else body,
    )


def account_snapshot(owner_connection):
    with owner_connection(ALICE) as db:
        return db.execute("""
            SELECT posted_minor AS balance,
                   (SELECT count(*) FROM pg02.transfer_orders) AS transfers,
                   (SELECT count(*) FROM pg02.wealth_orders) AS wealth_orders,
                   (SELECT count(*) FROM pg02.transactions) AS ledger_rows,
                   (SELECT count(*) FROM pg02.lifecycle_receipts) AS receipts,
                   (SELECT count(*) FROM pg02.security_authorizations WHERE consumed=1) AS consumed,
                   (SELECT count(*) FROM pg02.wealth_credits) AS credits,
                   (SELECT principal_cents FROM pg02.wealth_holdings) AS principal
              FROM core.accounts
        """).fetchone()


def test_amount_change_invalidates_the_old_preview(api, owner_connection):
    _, headers = login(api, ALICE)
    original = prepare(api, headers)
    old = confirmation(original)
    modified = checked(
        api.post(
            f"/api/me/tasks/{task_id(original)}/modify",
            headers=headers,
            json=dict(revision=old["revision"], step_id="operation", changes={"amount": "20"}),
        )
    )
    assert modified["preview"] is None
    modified = checked(
        api.post(
            f"/api/me/tasks/{task_id(original)}/resume",
            headers=headers,
            json={"revision": modified["task"]["revision"]},
        )
    )
    new = confirmation(modified)
    assert new["revision"] > old["revision"]
    assert new["preview_id"] != old["preview_id"]
    assert modified["preview"]["execution_digest"] != original["preview"]["execution_digest"]
    before = account_snapshot(owner_connection)
    assert checked(confirm(api, headers, original), 409)["code"] == "stale_revision"
    assert (
        checked(confirm(api, headers, modified, dict(new, preview_id=old["preview_id"])), 409)[
            "code"
        ]
        == "stale_preview"
    )
    assert account_snapshot(owner_connection) == before
    verify_payment(api, headers, modified, ALICE)
    assert checked(confirm(api, headers, modified))["task"]["status"] == "completed"
    assert account_snapshot(owner_connection)["balance"] == before["balance"] - 2000


def test_confirmed_transfer_replay_returns_original_order(api, owner_connection, monkeypatch):
    import transfer_service

    invocation = []
    execute_transfer = transfer_service.execute_transfer

    def capture(*args, **kwargs):
        invocation.append((pg02.current_context(), args, kwargs))
        return execute_transfer(*args, **kwargs)

    monkeypatch.setattr(transfer_service, "execute_transfer", capture)
    _, headers = login(api, ALICE)
    before = account_snapshot(owner_connection)
    task = prepare(api, headers)
    verify_payment(api, headers, task, ALICE)
    assert checked(confirm(api, headers, task))["task"]["status"] == "completed"
    after = account_snapshot(owner_connection)
    assert after == dict(
        before, balance=before["balance"] - 1000, transfers=1, ledger_rows=4, receipts=1, consumed=1
    )
    ((context, args, kwargs),) = invocation
    with owner_connection(ALICE) as db:
        order = db.execute(
            "SELECT transfer_id,idempotency_key FROM pg02.transfer_orders"
        ).fetchone()
    assert args[3] == order["idempotency_key"]
    with pg02.principal_scope(context):
        replay = execute_transfer(*args, **kwargs)
    assert replay["success"] and replay["data"]["idempotent_replay"]
    assert replay["data"]["transfer_id"] == order["transfer_id"]
    assert account_snapshot(owner_connection) == after


def test_commit_unknown_stops_and_does_not_replay(api, owner_connection, monkeypatch):
    import transfer_service

    points = []
    lookup = transfer_service._get_completed_transfer

    def fault(point):
        points.append(point)
        if point == "commit_before":
            raise psycopg.OperationalError("simulated commit acknowledgement loss")

    def lookup_after_fault(connection, key):
        if "commit_before" in points:
            raise psycopg.OperationalError("simulated recovery read failure")
        return lookup(connection, key)

    monkeypatch.setattr(pg02, "fault", fault)
    monkeypatch.setattr(transfer_service, "_get_completed_transfer", lookup_after_fault)
    _, headers = login(api, ALICE)
    task = prepare(api, headers)
    verify_payment(api, headers, task, ALICE)
    before = account_snapshot(owner_connection)
    response = confirm(api, headers, task)
    assert response.status_code in {200, 409}, response.text
    with owner_connection(ALICE) as db:
        state = db.execute("SELECT status FROM pg02.lifecycle_tasks").fetchone()
    assert state["status"] == "manual", (state, response.json())
    assert points.count("before_receipt") == points.count("commit_before") == 1
    assert account_snapshot(owner_connection) == before | {
        "consumed": account_snapshot(owner_connection)["consumed"]
    }
    assert confirm(api, headers, task).status_code == 409
    assert points.count("commit_before") == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE pg02.transactions SET amount_cents=amount_cents+1",
        "DELETE FROM pg02.transactions",
    ],
)
def test_immutable_ledger_rejects_migrator_tampering(pg, statement):
    with connect(pg.migration) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="immutable evidence"):
            db.execute(statement)


def test_deferred_wealth_trigger_rejects_a_late_snapshot_mismatch(
    api, owner_connection, monkeypatch
):
    _, headers = login(api, ALICE)
    with owner_connection(ALICE) as db:
        holding = db.execute("SELECT holding_id FROM pg02.wealth_holdings").fetchone()["holding_id"]
    before = account_snapshot(owner_connection)
    task = prepare(api, headers, tool="redeem_wealth_product", holding=holding)
    verify_payment(api, headers, task, ALICE)
    errors = []

    def fault(point):
        if point == "commit_before":
            db = pg02._transaction.get().raw
            db.execute("UPDATE core.accounts SET posted_minor=posted_minor+1")
            try:
                db.execute("SET CONSTRAINTS pg02.wealth_commit_integrity IMMEDIATE")
            except psycopg.errors.CheckViolation as failure:
                errors.append(failure.diag.message_primary)
                raise

    monkeypatch.setattr(pg02, "fault", fault)
    confirm(api, headers, task)
    assert errors == ["wealth commit snapshot mismatch"]
    assert account_snapshot(owner_connection) == before | {"consumed": before["consumed"] + 1}
