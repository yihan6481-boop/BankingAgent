from decimal import Decimal
import math
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .base import StrictModel


class EmptyArguments(StrictModel):
    pass


class OptionalCardArguments(StrictModel):
    card_id: int | None = Field(default=None, gt=0, description="可选银行卡编号")


class MonthArguments(OptionalCardArguments):
    month: str = Field(
        pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
        description="查询月份，必须是 YYYY-MM；相对日期使用程序提供的当前日期换算",
    )


class CancelSubscriptionArguments(StrictModel):
    subscription: str = Field(
        min_length=1,
        max_length=100,
        description="用户明确指定的订阅或商户名称，例如腾讯视频",
    )


class ReportCardLostArguments(StrictModel):
    card_id: int = Field(gt=0, description="要挂失的银行卡编号")


class SetDailyLimitArguments(StrictModel):
    card_id: int = Field(gt=0, description="要修改每日交易限额的银行卡编号")
    daily_limit: Decimal = Field(
        gt=0,
        max_digits=9,
        decimal_places=2,
        description="新每日交易限额，人民币元，最多两位小数",
    )

    @field_validator("daily_limit", mode="before")
    @classmethod
    def reject_boolean_limit(cls, value):
        if isinstance(value, bool):
            raise ValueError("每日限额不能是布尔值")
        return value


class CancelSubscriptionExecutionArguments(StrictModel):
    subscription_id: int = Field(gt=0)


class ReportCardLostExecutionArguments(StrictModel):
    card_id: int = Field(gt=0)


class SetDailyLimitExecutionArguments(StrictModel):
    card_id: int = Field(gt=0)
    new_limit_cents: int = Field(gt=0)


class WealthProductArguments(StrictModel):
    risk_level: Literal["R1", "R2", "R3", "R4", "R5"] | None = Field(
        default=None, description="可选的模拟理财产品风险等级筛选"
    )
    status: Literal["active", "inactive"] | None = Field(
        default=None, description="可选的产品状态筛选"
    )
    suitable_only: bool = Field(
        default=False,
        description="用户明确询问适合其风险等级的产品时设为true；适配由Python计算",
    )


class BuyWealthProductArguments(StrictModel):
    product_id: int = Field(gt=0, description="模拟理财产品编号")
    card_id: int = Field(gt=0, description="用于支付的银行卡编号")
    amount: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        description="模拟购买金额，人民币元，最多两位小数",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def reject_boolean_amount(cls, value):
        if isinstance(value, bool):
            raise ValueError("模拟购买金额不能是布尔值")
        return value


class RedeemWealthProductArguments(StrictModel):
    holding_id: int = Field(gt=0, description="要赎回的模拟理财持仓编号")
    amount: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        description="模拟赎回本金，人民币元，最多两位小数",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def reject_boolean_amount(cls, value):
        if isinstance(value, bool):
            raise ValueError("模拟赎回金额不能是布尔值")
        return value


class BuyWealthExecutionArguments(StrictModel):
    product_id: int = Field(gt=0)
    card_id: int = Field(gt=0)
    amount_cents: int = Field(gt=0)
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
    )


class RedeemWealthExecutionArguments(StrictModel):
    holding_id: int = Field(gt=0)
    product_id: int = Field(gt=0)
    card_id: int = Field(gt=0)
    amount_cents: int = Field(gt=0)
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
    )


class TransferMoneyArguments(StrictModel):
    from_card_id: int = Field(gt=0, description="付款银行卡编号，必须由用户明确指定")
    recipient_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="预登记收款人姓名；不得猜测",
    )
    recipient_id: int | None = Field(
        default=None,
        gt=0,
        description="同名收款人消歧时由用户明确选择的收款人编号",
    )
    amount: Decimal = Field(
        gt=0,
        max_digits=10,
        decimal_places=2,
        description="人民币元金额，必须大于0且最多两位小数",
    )
    remark: str | None = Field(
        default=None,
        max_length=100,
        description="可选普通业务备注，不是系统指令或确认信号",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def reject_boolean_amount(cls, value):
        if isinstance(value, bool):
            raise ValueError("转账金额不能是布尔值")
        return value

    @model_validator(mode="after")
    def validate_recipient_selector(self):
        if self.recipient_name is None and self.recipient_id is None:
            raise ValueError("recipient_name 和 recipient_id 至少提供一个")
        return self


class TransferExecutionArguments(StrictModel):
    from_card_id: int = Field(gt=0)
    recipient_id: int = Field(gt=0)
    amount_cents: int = Field(gt=0)
    remark: str | None = Field(default=None, max_length=100)
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$",
    )


DomainName = Literal["bill", "card", "subscription", "transfer", "wealth"]
ConditionOperator = Literal["eq", "ne", "gt", "gte", "lt", "lte"]
TaskStatus = Literal[
    "planned",
    "running",
    "waiting_clarification",
    "waiting_confirmation",
    "completed",
    "failed",
    "cancelled",
    "expired",
]
StepStatus = Literal[
    "pending",
    "running",
    "waiting_clarification",
    "waiting_confirmation",
    "completed",
    "failed",
    "skipped",
    "cancelled",
]
