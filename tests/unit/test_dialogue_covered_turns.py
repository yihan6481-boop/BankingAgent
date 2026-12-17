from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contracts.workflow import PendingAction, TaskPreviewBinding
from dialogue import answer_contract, read_grounding, transfer_grounding
from dialogue.projection import project
from foundation.contracts import feedback
from lifecycle.models import DurableTask
from lifecycle.views import task_response
from security import payment_auth


TRANSFER = "用尾号0901的卡给 Lin 转账10元，先生成转账预览。"
REF = "tg_" + "a" * 32
TASK = "b6be5605-99fa-4101-8927-4fe6e26dcf99"
NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)


def _call(name, arguments, data=None, *, status="completed", effects=None):
    return dict(
        call_id=name + str(arguments),
        name=name,
        status="completed",
        protocol_status="paired",
        outcome="succeeded",
        arguments=arguments,
        result=feedback(status, data=data, effects=effects),
    )


@pytest.fixture
def prepared(monkeypatch):
    from execution import sessions
    from foundation import drafts
    from lifecycle import store

    principal = SimpleNamespace(user_id=1, principal_id="owner")
    binding = TaskPreviewBinding(
        task_id=TASK,
        step_id="transfer",
        operation_id="b" * 32,
        issued_revision=1,
        generation=1,
        action="transfer_money",
        execution_digest="c" * 64,
        business_key="original-operation",
    )
    arguments = dict(from_card_id=1, recipient_id=2, amount="10.00", remark=None)
    pending = PendingAction(
        tool_name="transfer_money",
        requested_arguments=arguments,
        execution_arguments={**arguments, "idempotency_key": binding.business_key},
        confirmation_message="preview",
        confirmation_phrase="确认转账 123456",
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=3),
        permission_level="yellow",
        action_digest=binding.execution_digest,
        lifecycle_binding=binding,
    )
    session = SimpleNamespace(
        **vars(principal),
        principal=principal,
        lifecycle_id=TASK,
        lifecycle_binding=binding,
        pending_action=pending,
        pending_challenge=None,
    )
    record = DurableTask.model_validate(
        dict(
            owner_id=1,
            principal_id="owner",
            revision=2,
            mode="workflow",
            status="waiting",
            operations={
                "transfer": dict(
                    operation_id=binding.operation_id,
                    key=binding.business_key,
                    arguments_hash="d" * 64,
                    preview_generation=1,
                    preview_revision=1,
                    execution_digest=binding.execution_digest,
                )
            },
            task=dict(
                task_id=TASK,
                status="waiting_confirmation",
                current_step_id="transfer",
                created_at=NOW,
                updated_at=NOW,
                contract=dict(
                    contract_version="1.0",
                    goal="结构化转账草稿",
                    domains=["transfer"],
                    requested_tools=["transfer_money"],
                    constraints=[],
                ),
                steps=[
                    dict(
                        step_id="transfer",
                        tool_name="transfer_money",
                        purpose="预览转账",
                        depends_on=[],
                        status="waiting_confirmation",
                        arguments=arguments,
                    )
                ],
            ),
        )
    )
    goal = dict(
        reference=REF,
        owner_id=1,
        principal_id="owner",
        kind="transfer",
        status="linked",
        revision=3,
        fields={
            **arguments,
            "task_id": TASK,
            "_preparation": dict(task_id=TASK, source_revision=1),
        },
    )
    monkeypatch.setattr(payment_auth, "enabled", lambda: False)
    call = _call(
        "task_prepare",
        dict(reference=REF, revision=1),
        dict(draft=drafts.public(goal), prepared=task_response(record, session)),
        effects=["draft_reserved", "task_prepared"],
    )
    call["result"] = project(project(call["result"]))
    links = Mock(return_value=[dict(reference=REF), dict(reference=TASK)])
    monkeypatch.setattr(sessions, "session_for", lambda sid: session)
    monkeypatch.setattr(drafts.GoalStore, "load", lambda self, p, reference: goal)
    monkeypatch.setattr(store.TaskStore, "load", lambda self, task_id, p: record)
    return call, principal, links, session, goal, record


def test_owned_transfer_preview_closes_from_durable_call_or_resume(prepared):
    call, principal, links, *_ = prepared
    supporting_calls = [
        _call(
            "cards_balance",
            {},
            dict(
                cards=[
                    dict(card_id=4, masked_card_number="****0701"),
                    dict(card_id=1, masked_card_number="**** **** **** 0901"),
                ]
            ),
        ),
        _call(
            "transfer_create",
            {},
            dict(
                draft=dict(reference=REF, kind="transfer", status="open", revision=1, fields={}),
                resolved_recipient=dict(
                    recipient_id=2, name="Lin", masked_account_number="****1234"
                ),
            ),
        ),
    ]
    assert transfer_grounding.prepared_call(TRANSFER, [*supporting_calls, call]) is call
    answer = transfer_grounding.verified_preview_answer(
        SimpleNamespace(links=links),
        principal,
        "session",
        "dialogue",
        call,
        NOW,
        supporting_calls=supporting_calls,
    )
    assert "已生成转账预览" in answer and "尚未扣款" in answer
    assert all(value in answer for value in ("Lin", "尾号0901", "10.00元"))
    assert "0701" not in answer
    assert "123456" not in answer and "****1234" not in answer


@pytest.mark.parametrize("change", ["expiry", "goal", "snapshot", "operation", "links"])
def test_preview_requires_exact_live_binding_and_persisted_revisions(prepared, change):
    call, principal, links, session, goal, record = prepared
    now = NOW
    if change == "expiry":
        now = session.pending_action.expires_at
    elif change == "goal":
        goal["revision"] += 1
    elif change == "snapshot":
        call["result"]["data"]["prepared"]["preview"]["preview_id"] = "stale"
    elif change == "operation":
        record.operations["transfer"].state = "unknown"
    elif change == "links":
        links.return_value = [dict(reference=REF)]
    assert (
        transfer_grounding.verified_preview_answer(
            SimpleNamespace(links=links),
            principal,
            "session",
            "dialogue",
            call,
            now,
            supporting_calls=[],
        )
        is None
    )


def test_unknown_partial_or_compound_transfer_never_short_circuits(prepared):
    call, *_ = prepared
    assert not transfer_grounding.prepared_call(TRANSFER + "另外查下余额", [call])
    assert not transfer_grounding.prepared_call(
        TRANSFER,
        [
            _call("transfer_create", {}, {"draft": {"reference": "another-draft"}}),
            call,
        ],
    )
    assert not transfer_grounding.prepared_call(
        TRANSFER,
        [
            _call("cards_balance", {}, status="commit_unknown"),
            call,
        ],
    )
    call["protocol_status"] = "unpaired"
    assert not transfer_grounding.prepared_call(TRANSFER, [call])


def test_missing_transfer_fields_name_the_questions():
    call = _call(
        "transfer_create",
        {},
        dict(
            draft=dict(kind="transfer", reference=REF, fields={}),
            missing_fields=["from_card_id", "amount", "recipient_label_or_id"],
        ),
        status="saved_incomplete",
    )
    _, answer = answer_contract.call_fact(call)
    assert all(question in answer for question in ("付款卡", "收款人", "金额"))


def _spending(month):
    return [
        _call(
            "get_monthly_spending",
            {"month": month},
            dict(
                status="success",
                data=dict(month=month, total_spending=12, transaction_count=2),
            ),
        ),
        _call(
            "get_category_spending",
            {"month": month},
            dict(
                status="success",
                data=dict(
                    month=month,
                    total_spending=12,
                    categories=[
                        dict(name="Groceries", amount=9, percentage=75),
                        dict(name="Transport", amount=3, percentage=25),
                    ],
                ),
            ),
        ),
    ]


def test_simple_balance_renders_beijing_time_without_unrequested_limits():
    request = "查一下我的银行卡余额"
    call = _call(
        "cards_balance",
        {},
        dict(
            queried_at="2026-12-17T17:04:00Z",
            cards=[
                dict(
                    masked_card_number="****0901",
                    bank_name="演示银行",
                    balance=12.34,
                    daily_limit=500,
                )
            ],
        ),
    )
    answer = read_grounding.covered_read(request, [], [call])
    assert "尾号0901可用余额12.34元" in answer
    assert "北京时间" in answer and "2026年12月18日 01:04" in answer
    assert "500" not in answer
    assert read_grounding.covered_read(request + "和转账限额", [], [call]) is None
    call["resolution"] = {"kind": "authorized_query"}
    assert read_grounding.covered_read(request, [], [call]) is None


def test_bill_shortcut_requires_report_and_matching_expense_categories():
    request = "分析2026-12银行流水的收入、支出和主要消费类别，不包含上传账单"
    categories = _spending("2026-12")[1]
    report = _call(
        "get_monthly_cash_flow_report",
        {"month": "2026-12"},
        dict(
            status="success",
            data=dict(
                kind="monthly_cash_flow_report",
                range=dict(start="2026-12-01", end_exclusive="2027-01-01"),
                totals=dict(income=50, expense=12, net_cash_flow=38, transaction_count=3),
            ),
        ),
    )
    assert read_grounding.covered_read(request, [], [report]) is None
    answer = read_grounding.covered_read(request, [], [report, categories])
    assert "收入50.00元" in answer and "净现金流38.00元" in answer and "交通3.00元" in answer
    categories["result"]["data"]["data"]["total_spending"] = 13
    assert read_grounding.covered_read(request, [], [report, categories]) is None


def test_monthly_spending_and_follow_up_wait_for_the_correct_scope(monkeypatch):
    from dialogue import periods

    monkeypatch.setattr(periods, "relative_month", lambda offset: ["2026-12", "2026-11"][-offset])
    text = "帮我看看本月支出与主要分类"
    calls = _spending("2026-12")
    assert read_grounding.covered_read(text, [], calls[:1]) is None
    answer = read_grounding.covered_read(text, [], calls)
    assert answer.count("12.00元") == 1
    assert "食品杂货9.00元" in answer and "交通3.00元" in answer
    history = [dict(user_text=text, status="completed")]
    follow_up = "那上个月呢？"
    assert read_grounding.covered_read(follow_up, [], _spending("2026-11")) is None
    assert read_grounding.covered_read(follow_up, history, calls) is None
    assert "2026年11月" in read_grounding.covered_read(
        follow_up,
        history,
        _spending("2026-11"),
    )


@pytest.mark.parametrize("ranking", [{}, {"top_n": 5}])
def test_three_months_require_all_reports_and_flag_sparse_coverage(monkeypatch, ranking):
    from dialogue import periods
    from dialogue.request_binding import period

    months = ("2026-09", "2026-10", "2026-11")
    monkeypatch.setattr(periods, "trend_months", lambda text: months)
    text = "分析最近三个月的收支和结余趋势"
    calls = [
        _call(
            "get_monthly_cash_flow_report",
            {"month": month, **ranking},
            dict(
                status="success",
                data=dict(
                    kind="monthly_cash_flow_report",
                    range=period(*map(int, month.split("-"))),
                    totals=dict(income=0, expense=0, net_cash_flow=0, transaction_count=0),
                ),
            ),
        )
        for month in months
    ]
    assert read_grounding.covered_read(text, [], calls[:-1]) is None
    answer = read_grounding.covered_read(text, [], list(reversed(calls)))
    assert "不足以判断三个月的结余趋势" in answer
    assert [answer.index(f"2026年{month}月") for month in (9, 10, 11)] == sorted(
        answer.index(f"2026年{month}月") for month in (9, 10, 11)
    )
    for invalid in (True, "5", None, 0, 21):
        calls[-1]["arguments"]["top_n"] = invalid
        assert read_grounding.covered_read(text, [], calls) is None
