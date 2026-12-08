"""Redacted validation errors for uploaded bills."""

from fastapi.responses import JSONResponse

from .models import Candidate


def validation_error(exc):
    # Never serialize Pydantic input/ctx/msg: any may contain private input.
    fields = []
    safe_names = {
        "body",
        "query",
        "path",
        "revision",
        "digest",
        "row_ids",
        "text",
        "rows",
        "platform",
        "row_id",
        "value",
        "included",
        "reviewed",
        "duplicate_resolution",
        "document_id",
        "start",
        "end_exclusive",
        "merchant",
        *Candidate.model_fields,
    }
    for item in exc.errors()[:30]:
        loc = [
            str(p) if isinstance(p, int) else p if p in safe_names else "field" for p in item["loc"]
        ]
        field = loc[-1] if loc else "body"
        suggestion = {
            "text": "请刷新页面后使用确认保存；确认文本须使用固定协议常量。",
            "revision": "请重新打开当前批次，使用最新整数版本。",
            "digest": "请重新读取最新批次摘要后确认。",
            "row_ids": "请至少选择一条当前可见明细。",
            "amount_cents": "金额请输入大于零且最多两位小数的元数。",
            "date": "请填写含年份的有效日期。",
        }.get(field, "请核对该行字段、必填项及选项后重试。")
        fields.append({"path": ".".join(loc), "type": item["type"], "suggestion": suggestion})
    return JSONResponse(
        status_code=422,
        content={
            "contract_version": "bill-vision-1.0",
            "error": {
                "code": "billvision_invalid_request",
                "message": "账单请求字段不合法："
                + "；".join(x["path"] + "：" + x["suggestion"] for x in fields),
                "fields": fields,
            },
        },
        headers={"Cache-Control": "no-store"},
    )
