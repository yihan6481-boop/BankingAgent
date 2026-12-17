"""Calendar scope and feature registration regressions."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from dialogue import periods
from dialogue.literal_binding import contradiction


@pytest.mark.parametrize(
    "anchor,months",
    [
        ((2026, 12, 17), ("2026-09", "2026-10", "2026-11")),
        ((2026, 1, 1), ("2025-10", "2025-11", "2025-12")),
        ((2024, 3, 31), ("2023-12", "2024-01", "2024-02")),
        ((2024, 2, 29), ("2023-11", "2023-12", "2024-01")),
    ],
)
def test_complete_business_months(monkeypatch, anchor, months):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            assert tz == periods.BUSINESS_TIMEZONE
            return datetime(*anchor, tzinfo=tz)

    monkeypatch.setattr(periods, "datetime", Clock)
    for text in (
        "最近几个月存下多少钱",
        "分析一下我近期的结余趋势",
        "最近3个完整自然月的现金流",
        "最近三个月的收支，不包含当月",
    ):
        assert periods.trend_months(text) == months
        assert (
            contradiction(text, "get_monthly_cash_flow_report", {"month": periods.relative_month()})
            == "request_scope_conflict"
        )
    assert periods.trend_months("最近三个月收支，含本月") == (*months[1:], periods.relative_month())
    for text in (
        "2024年2月现金流",
        "最近13个月的收支趋势",
        "最近30天收支趋势",
        "近期结余趋势从1月到4月",
    ):
        assert not periods.trend_months(text)


def test_registered_capabilities_only(monkeypatch):
    from api import plugins
    from api.mobile import capabilities

    app = SimpleNamespace(state=SimpleNamespace())
    monkeypatch.setattr(plugins, "enabled", lambda name: name in {"voice", "assistance"})

    def fake_import(module):
        if module == "api.assistance":
            raise ImportError(name="dependency")
        return SimpleNamespace(register=lambda app: None)

    monkeypatch.setattr(plugins, "import_module", fake_import)
    plugins.register_optional_plugins(app)
    response = capabilities(SimpleNamespace(app=app), "session", None)
    assert response["voice_available"]
    assert not response["assistance_available"]
    assert not response["billvision_available"]
    assert response["manual_available"]


def test_independent_month_and_compound_amount():
    text = "分析近期收支趋势，另外查本月的现金流"
    assert len(periods.trend_months(text)) == 3
    assert not contradiction(
        text, "get_monthly_cash_flow_report", {"month": periods.relative_month()}
    )
    for text in ("给 Lin 转10块钱5角", "给 Lin 转10块5", "给 Lin 转10元五角"):
        assert contradiction(text, "transfer_create", {"fields": {"amount": 10}})
    assert contradiction("给 Lin 转10块钱", "transfer_create", {"fields": {"amount": 1}})
    assert not contradiction("给 Lin 转10块钱", "transfer_create", {"fields": {"amount": 10}})


def test_explicit_month_is_independent_of_trend():
    text = "分析近期收支趋势，另外查2026年5月的现金流"
    months = periods.trend_months(text)
    assert len(months) == 3
    for month in (*months, "2026-05"):
        assert not contradiction(text, "get_monthly_cash_flow_report", {"month": month})


@pytest.mark.parametrize("amount", ["10,500", "10，500", "-10", "10 500", "1.234", "10元又5角"])
def test_reject_partial_transfer_amount(amount):
    text = f"给 Lin 转账{amount}元"
    assert contradiction(text, "transfer_create", {"fields": {"amount": 500}})
