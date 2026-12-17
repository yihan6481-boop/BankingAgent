"""Exercise dialogue SSE over HTTP with the real PG17 dialogue and task stores."""

import json
import socket
from threading import Event, Thread

import httpx
import pytest
import uvicorn

from conftest import checked, login, verify_payment
from test_financial_transactions import account_snapshot
from tools.seed_demo import TENANTS

ALICE, BOB, _ = TENANTS


@pytest.fixture
def streaming_api(api):
    # TestClient owns the application lifespan. A separate loopback transport
    # lets the test consume bytes while that same application is still producing them.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        server = uvicorn.Server(
            uvicorn.Config(api.app, lifespan="off", ws="none", log_level="warning")
        )
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            with httpx.Client(
                base_url=f"http://{host}:{port}", timeout=15, trust_env=False
            ) as client:
                yield client
        finally:
            server.should_exit = True
            worker.join(timeout=15)
            assert not worker.is_alive(), "SSE test server did not stop"


def stream_turn(client, path, headers, body):
    with client.stream("POST", f"{path}/messages/stream", headers=headers, json=body) as response:
        assert response.status_code == 200, response.read().decode()
        assert response.headers["content-type"].split(";", 1)[0] == "text/event-stream"
        for line in response.iter_lines():
            if line.startswith("data:"):
                frame = json.loads(line.removeprefix("data:"))
                assert frame["client_message_id"] == body["client_message_id"]
                assert frame["type"] != "error", frame
                yield frame


def dialogue_path(api, headers):
    cid = checked(api.post("/api/me/dialogues", headers=headers))["id"]
    return f"/api/me/dialogues/{cid}"


def test_read_stream_delivers_live_deltas_and_persists_turns(
    api, streaming_api, owner_connection, monkeypatch
):
    from dialogue.loop import _DialogueTurn

    _, headers = login(api, ALICE)
    path = dialogue_path(api, headers)
    cid = path.rsplit("/", 1)[-1]
    first = dict(client_message_id="calendar-first", message="今天星期几")
    first_frames = list(stream_turn(streaming_api, path, headers, first))
    assert first_frames[-1]["type"] == "complete"
    assert first_frames[-1]["history_turns"] == 0
    assert first_frames[-1]["dialogue"]["turns"][0]["status"] == "completed"

    release = Event()
    emit = _DialogueTurn._emit

    def wait_after_first_delta(turn, kind, **data):
        emit(turn, kind, **data)
        if kind == "delta" and not release.is_set():
            assert release.wait(10), "HTTP client did not receive the first delta during generation"

    monkeypatch.setattr(_DialogueTurn, "_emit", wait_after_first_delta)
    second = dict(client_message_id="calendar-second", message="今天几号")
    frames = []
    try:
        for frame in stream_turn(streaming_api, path, headers, second):
            frames.append(frame)
            if frame["type"] == "delta" and not release.is_set():
                with owner_connection(ALICE) as db:
                    row = db.execute(
                        "SELECT status FROM pg02.dialogue_turns WHERE dialogue_id=%s AND id=%s",
                        (cid, frame["turn_id"]),
                    ).fetchone()
                assert row == {"status": "running"}
                release.set()
    finally:
        release.set()

    kinds = [frame["type"] for frame in frames]
    assert kinds[:3] == ["accepted", "tool_status", "tool_status"]
    assert [frame["status"] for frame in frames[1:3]] == ["started", "finished"]
    assert kinds[-2:] == ["grounding", "complete"]
    assert len(kinds[3:-2]) > 1 and set(kinds[3:-2]) == {"delta"}
    assert frames[-2]["checked"] and frames[-2]["matched"]

    complete = frames[-1]
    assert complete["routed_domains"] == ["core_account"]
    assert complete["injected_tool_count"] > 0
    assert 0 < complete["schema_bytes"] < 6000
    assert complete["history_turns"] == 1
    assert complete["ttft_ms"] >= 0
    assert complete["publication"] == "reviewed_segments"
    assert complete["dialogue"]["id"] == cid
    turns = complete["dialogue"]["turns"]
    with owner_connection(ALICE) as db:
        persisted = db.execute(
            """SELECT id, number, client_id, user_text, status, answer, usage
               FROM pg02.dialogue_turns WHERE dialogue_id=%s ORDER BY number""",
            (cid,),
        ).fetchall()
    assert len(persisted) == len(turns) == 2
    assert "".join(frame["text"] for frame in frames[3:-2]) == persisted[-1]["answer"]
    for request, row, view in zip((first, second), persisted, turns, strict=True):
        assert row["id"] == view["id"]
        assert row["number"] == view["number"]
        assert row["client_id"] == view["client_message_id"] == request["client_message_id"]
        assert row["user_text"] == view["message"] == request["message"]
        assert row["status"] == view["status"] == "completed"
        assert row["answer"] == view["answer"]
        assert all(row["usage"][key] == value for key, value in view["metadata"].items())
    assert all(complete[key] == value for key, value in turns[-1]["metadata"].items())


def test_transfer_stream_only_prepares_a_bound_preview(api, streaming_api, owner_connection):
    _, headers = login(api, ALICE)
    path = dialogue_path(api, headers)
    body = dict(
        client_message_id="transfer-preview",
        message=f"准备转账 card:{ALICE.number} recipient:{ALICE.number} 金额10元",
    )
    before = account_snapshot(owner_connection)
    frames = list(stream_turn(streaming_api, path, headers, body))
    assert frames[-1]["type"] == "complete"
    (turn,) = frames[-1]["dialogue"]["turns"]
    assert turn["status"] == "completed", turn
    assert [call["name"] for call in turn["calls"]] == ["transfer_create", "task_prepare"]
    assert all(call["result"]["status"] == "completed" for call in turn["calls"])
    assert account_snapshot(owner_connection) == before

    prepared = turn["calls"][-1]["result"]["data"]["prepared"]
    task = checked(api.get(f"{path}/ui-state", headers=headers))["task"]
    assert task and task["task"]["status"] == "waiting", turn["calls"]
    task_id = task["task"]["task"]["task_id"]
    preview = task["preview"]
    assert task_id and task_id == prepared["task"]["task"]["task_id"]
    assert task["task"]["revision"] == prepared["task"]["revision"] > 0
    assert preview["preview_id"] == prepared["preview"]["preview_id"]
    assert len(preview["preview_id"]) == 64
    assert task["challenge"]["status"] == "pending"
    confirmation = dict(
        revision=task["task"]["revision"],
        preview_id=preview["preview_id"],
        text=preview["confirmation_phrase"] or "确认",
    )
    confirm_path = f"{path}/tasks/{task_id}/confirm"
    for change, code in (
        ({"revision": confirmation["revision"] + 1}, "stale_revision"),
        ({"preview_id": "f" * 64}, "stale_preview"),
    ):
        response = api.post(confirm_path, headers=headers, json=confirmation | change)
        assert checked(response, 409)["code"] == code
    assert account_snapshot(owner_connection) == before

    verify_payment(api, headers, task, ALICE)
    confirmed = checked(api.post(confirm_path, headers=headers, json=confirmation))
    assert confirmed["task"]["status"] == "completed"
    after = account_snapshot(owner_connection)
    assert after == dict(
        before,
        balance=before["balance"] - 1000,
        transfers=before["transfers"] + 1,
        ledger_rows=before["ledger_rows"] + 1,
        receipts=before["receipts"] + 1,
        consumed=before["consumed"] + 1,
    )
    response = api.post(confirm_path, headers=headers, json=confirmation)
    assert checked(response, 409)["code"] == "stale_revision"
    replay = list(stream_turn(streaming_api, path, headers, body))
    assert [frame["type"] for frame in replay] == ["accepted", "complete"]
    (replayed_turn,) = replay[-1]["dialogue"]["turns"]
    assert replayed_turn["id"] == turn["id"]
    assert replayed_turn["calls"] == turn["calls"]
    assert account_snapshot(owner_connection) == after


def test_natural_transfer_preview_then_cancel_without_debit(api, streaming_api, owner_connection):
    _, headers = login(api, ALICE)
    path = dialogue_path(api, headers)
    before = account_snapshot(owner_connection)
    body = dict(
        client_message_id="plain-preview",
        message="用尾号0901的卡给 Lin 转账10元，先生成转账预览。",
    )
    frames = list(stream_turn(streaming_api, path, headers, body))
    turn = frames[-1]["dialogue"]["turns"][-1]
    assert turn["status"] == "completed", turn["answer"]
    assert [c["name"] for c in turn["calls"]][-1:] == ["task_prepare"], turn["answer"]
    assert frames[-2].get("server_generated"), turn["answer"]
    assert "预览" in turn["answer"] and "未扣款" in turn["answer"]
    assert all(value in turn["answer"] for value in ("0901", "Lin", "10.00元"))
    assert "草稿已保存" not in turn["answer"]
    task = checked(api.get(f"{path}/ui-state", headers=headers))["task"]
    assert task["preview"] and task["task"]["status"] == "waiting"
    tid = task["task"]["task"]["task_id"]
    cancel = dict(revision=task["task"]["revision"], action="cancel")
    url = f"{path}/tasks/{tid}/action"
    result = checked(api.post(url, headers=headers, json=cancel))
    assert result["task"]["status"] == "cancelled"
    assert result["task"]["task"]["task_id"] == tid
    assert account_snapshot(owner_connection) == before
    replay = list(stream_turn(streaming_api, path, headers, body))
    assert [frame["type"] for frame in replay] == ["accepted", "complete"]
    assert replay[-1]["dialogue"]["turns"][-1]["id"] == turn["id"]
    assert account_snapshot(owner_connection) == before


def test_cancel_never_overwrites_unknown_operation(
    api, streaming_api, owner_connection, monkeypatch
):
    from lifecycle import service

    _, headers = login(api, ALICE)
    path = dialogue_path(api, headers)
    before = account_snapshot(owner_connection)
    body = dict(
        client_message_id="unknown-outcome",
        message="用尾号0901的卡给 Lin 转账10元，先生成转账预览。",
    )
    list(stream_turn(streaming_api, path, headers, body))
    task = checked(api.get(f"{path}/ui-state", headers=headers))["task"]
    assert task["preview"]
    tid = task["task"]["task"]["task_id"]
    original = service.reconcile

    def unknown(record):
        # Simulate losing the submission result before the user's cancellation.
        assert record.task.task_id == tid
        record.operations[record.task.steps[0].step_id].state = "unknown"
        return original(record)

    monkeypatch.setattr(service, "reconcile", unknown)
    response = checked(
        api.post(
            f"{path}/tasks/{tid}/action",
            headers=headers,
            json=dict(revision=task["task"]["revision"], action="cancel"),
        )
    )
    assert response["task"]["status"] == "manual"
    assert response["task"]["task"]["steps"][0]["status"] != "cancelled"
    assert not response.get("preview")
    assert account_snapshot(owner_connection) == before


def test_home_and_bill_questions_stream_verified_months(api, streaming_api):
    from dialogue.periods import relative_month

    _, headers = login(api, ALICE)
    path = dialogue_path(api, headers)
    for index, (message, expected) in enumerate(
        [
            ("帮我看看本月支出与主要分类", [relative_month()]),
            ("那上个月呢？", [relative_month(-1)]),
            ("分析一下我近期的结余趋势", [relative_month(n) for n in (-3, -2, -1)]),
            (
                f"分析{relative_month()}银行流水的收入、支出和主要消费类别，不包含上传账单",
                [relative_month()],
            ),
        ]
    ):
        frames = list(
            stream_turn(
                streaming_api,
                path,
                headers,
                dict(client_message_id=f"home-query-{index}", message=message),
            )
        )
        turn = frames[-1]["dialogue"]["turns"][-1]
        assert turn["status"] == "completed", turn["answer"]
        assert frames[-2].get("server_generated"), (index, turn["answer"])
        assert "".join(f["text"] for f in frames if f["type"] == "delta") == turn["answer"]
        assert {call["arguments"]["month"] for call in turn["calls"]} == set(expected)
        if index in {0, 3}:
            assert "36.04" in turn["answer"] and "27.03" in turn["answer"]
        if index == 2:
            assert "不足" in turn["answer"]


def test_stream_rejects_another_tenants_dialogue(api, streaming_api, owner_connection):
    _, alice_headers = login(api, ALICE)
    _, bob_headers = login(api, BOB)
    path = dialogue_path(api, alice_headers)
    cid = path.rsplit("/", 1)[-1]
    body = dict(client_message_id="bob-isolation", message="今天星期几")
    response = streaming_api.post(f"{path}/messages/stream", headers=bob_headers, json=body)
    checked(response, 404)
    assert response.headers["content-type"].startswith("application/json")
    with owner_connection(BOB) as db:
        assert db.execute("SELECT id FROM pg02.dialogues WHERE id=%s", (cid,)).fetchone() is None
    with owner_connection(ALICE) as db:
        rows = db.execute("SELECT id FROM pg02.dialogue_turns WHERE dialogue_id=%s", (cid,))
        assert rows.fetchall() == []
