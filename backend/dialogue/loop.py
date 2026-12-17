"""Bounded LLM dialogue. Business state changes only through the tool bridge."""

from dataclasses import dataclass
import json
import time
import os
import math
from pydantic import ValidationError
from lifecycle.store import TaskError
from foundation.contracts import feedback, classify
from storage.pg02 import verified_owned_session, principal_scope
from security.service import get_security_services
from .provider import create_provider, ModelError
from .budget import BudgetError
from .context import assemble, ContextError, MODEL_WINDOW_TURNS
from .projection import project, safe_text, user_text
from .store import DialogueStore
from .tools import catalog, execute, is_read_tool
from .tool_router import route, routed_domains, schema_size, telemetry
from .links import tool_scope
from . import answer_contract as answers


@dataclass(frozen=True)
class Limits:
    requests: int = 8
    tools: int = 12
    seconds: float = 240
    corrections: int = 2
    context_bytes: int = 64000

    @classmethod
    def configured(cls):
        try:
            value = cls(
                requests=int(os.getenv("BA_R2_MAX_REQUESTS", "8")),
                tools=int(os.getenv("BA_R2_MAX_TOOLS", "12")),
                seconds=float(os.getenv("BA_R2_MAX_SECONDS", "240")),
                corrections=int(os.getenv("BA_R2_MAX_CORRECTIONS", "2")),
                context_bytes=int(os.getenv("BA_R2_CONTEXT_BYTES", "64000")),
            )
            if not (
                1 <= value.requests <= 8
                and 1 <= value.tools <= 12
                and math.isfinite(value.seconds)
                and 0 < value.seconds <= 240
                and 0 <= value.corrections <= 2
                and 24000 <= value.context_bytes <= 128000
            ):
                raise ValueError()
            return value
        except ValueError:
            raise TaskError("invalid_r2_limits", status=503) from None


ERRORS = {
    "model_disabled": "AI调用在服务端被禁用；请检查是否以experience模式启动。手动业务仍可使用。",
    "model_http_401": "模型服务商未接受现有凭据（HTTP 401）；需要核对API密钥。未自动重试。",
    "model_http_402": "模型服务商余额不足（HTTP 402）；需要在服务商账户充值。未重置本地账本。",
    "model_http_429": "模型服务商限流（HTTP 429）；请稍后重试。本地额度和服务商限流分别统计。",
    "answer_contract_invalid": "回复结构连续未通过校验，本轮未完成自然答复。已执行工具的结果与记忆操作状态仍保留，请按原引用核实；不会重放保存。",
    "answer_correction_service_failure": "答复纠正阶段发生服务异常，未完成回答。原校验失败与异常类型已分别记录；已核实工具结果保留，未重新执行业务。",
    "answer_evidence_unavailable": "本轮答复证据暂时无法核实，未发布未经核实的内容；请读取原轮次或任务状态，未重新执行业务。",
    "memory_changed_during_answer": "长期资料在本轮生成期间发生更正、撤回或删除，已停止展示可能过期的回答。银行工具结果仍保留，请按当前状态继续核实。",
    "paid_budget_exhausted": "本次模型预算不足以预留下一请求，已停止付费调用。已保存的工具结果和任务仍保留，请核对当前状态；系统不会切换账本或自动重试。",
    "budget_configuration_invalid": "模型预算配置无效，未发出付费请求。请检查服务端预算配置；已保存业务状态不受影响。",
    "budget_configuration_mismatch": "模型预算批次与账本不匹配，已拒绝付费调用。请检查服务端配置；没有重置账本。",
    "generation_cancelled": "已停止等待。已完成的操作不会因此撤销，请查看下方真实状态。",
    "loop_budget_exhausted": "本轮处理已达到限制。已保存的草稿和工具结果仍保留，请查看当前目标状态。",
    "required_context_exceeds_budget": "当前消息和必要业务状态超出输入预算，未丢弃条件继续操作。请分开处理目标或缩小查询范围。",
    "no_progress": "本轮出现重复且没有进展的调用，已停止。已保存的目标和真实结果仍保留。",
    "parameter_corrections_exhausted": "工具参数连续校验失败，已停止本轮。已保存的字段仍保留，请查看当前目标。",
    "semantic_review_unavailable": "答复核对服务暂时不可用，本轮自然答复未完成。已取得的有效业务结果仍保留；请核实原轮次，不必重新办理。",
    "semantic_review_protocol_invalid": "答复核对服务返回了无法解析的格式，本轮自然答复未完成。已取得的有效结果仍保留。",
    "semantic_review_tool_call_denied": "答复核对服务返回了不允许的工具调用，本轮自然答复未完成。未执行该调用。",
    "semantic_review_budget_exhausted": "本轮答复核对次数已用完，未发布未经核对的说明。已取得的有效结果仍保留。",
    "answer_semantically_unverified": "这次生成的答复未通过事实与语义核对，已停止发布。已取得的有效业务结果仍保留，可以核实原轮次。",
    "model_refused": "模型服务拒绝生成本轮答复。已保存的业务结果仍保留。",
    "model_timeout": "模型回复等待超时，本轮答复未完成。已保存的业务结果仍保留，请核实原轮次。",
    "model_protocol_invalid": "模型服务返回的回答协议无法解析，本轮答复未完成。已保存的业务结果仍保留。",
    "model_stream_incomplete": "模型回复连接未完整结束，本轮答复未完成。已保存的结果仍保留，请核实原轮次。",
    "model_stream_timeout": "模型回复接收超时，本轮答复未完成。已保存的结果仍保留，请核实原轮次。",
}
ERRORS.update(
    intent_review_context_exceeded="本次计划核对所需信息过多，尚未执行该计划。可以明确当前目标后再试。",
    intent_review_unavailable="计划核对服务暂时不可用，本次计划未执行，请稍后再试。",
    intent_review_protocol_invalid="计划核对服务没有返回有效结果，本次计划未执行。",
    intent_review_budget_exhausted="本轮已预留答复收尾，本次额外计划未执行。",
    thinking_history_expired="旧工具会话协议已到期，请按原引用核实；不会重放业务。",
)
ERRORS.update(
    answer_contract_invalid="这次答复格式未能整理好，可重新组织答复。已核实结果保留。",
    answer_semantically_unverified="这次答复未通过核对，可基于本轮结果重新组织。",
    semantic_review_unavailable="答复核对服务暂时不可用，可稍后重新组织答复。已核实结果保留。",
)


MEMORY_WRITES = frozenset(
    {
        "memory_save",
        "memory_save_business",
        "memory_replace",
        "memory_delete",
        "memory_exclude_turn",
    }
)


class DialogueLoop:
    def __init__(self, provider=None, limits=None, allowed_tools=None, *, on_event=None):
        self.provider = provider or create_provider()
        self.limits = limits or Limits.configured()
        self.store = DialogueStore()
        self.allowed_tools = allowed_tools
        self.on_event = on_event

    def retain_protocol(self, tid, slot, public_message, model_message):
        retain = getattr(self.provider, "retain_protocol", None)
        if callable(retain):
            retain(tid, slot, public_message, model_message)

    def run(
        self,
        p,
        sid,
        cid,
        client_id,
        text,
        *,
        resume_turn=None,
        answer_request_id=None,
        authorization_revision=None,
    ):
        from execution.sessions import session_lock
        from security.support import assert_new_automation

        with session_lock(sid):
            assert_new_automation(sid)
        original_limits = self.limits
        try:
            return self._run(
                p,
                sid,
                cid,
                client_id,
                text,
                resume_turn=resume_turn,
                answer_request_id=answer_request_id,
                authorization_revision=authorization_revision,
            )
        finally:
            self.limits = original_limits

    def _run(
        self,
        p,
        sid,
        cid,
        client_id,
        text,
        *,
        resume_turn=None,
        answer_request_id=None,
        authorization_revision=None,
    ):
        text = user_text(text)
        answer_only = answer_request_id is not None
        turn, fresh = (
            self.store.begin_answer_retry(
                p,
                cid,
                resume_turn,
                answer_request_id,
                self.limits.seconds + 10,
                **(
                    {"authorization_revision": authorization_revision}
                    if authorization_revision is not None
                    else {}
                ),
            )
            if answer_only
            else self.store.resume(p, cid, resume_turn, self.limits.seconds + 10)
            if resume_turn
            else self.store.begin(p, cid, client_id, text, self.limits.seconds + 10)
        )
        if not fresh:
            return turn
        if answer_only:
            from dataclasses import replace

            self.limits = replace(self.limits, requests=2, corrections=0)
        return _DialogueTurn(self, p, sid, cid, turn, answer_only).run()


class _DialogueTurn:
    """State shared by one turn's generation, dispatch, and answer review."""

    def __init__(self, loop, p, sid, cid, turn, answer_only):
        self.loop = loop
        self.p = p
        self.sid = sid
        self.cid = cid
        self.turn = turn
        self.answer_only = answer_only
        self.text = self.turn["user_text"]
        self.tid = self.turn["id"]
        self.start = time.monotonic()
        self.exchanges = [] if self.answer_only else list(self.turn["exchanges"])
        self.seen = set()
        self.corrections = 0
        self.answer_correction = self.answer_only
        self.answer_failures = 0
        self.facts = []
        self.current_text = self.text
        self.review_history_input = []
        self.last_candidate = None
        self.stop_reason = None
        self.usage = dict(requests=0, tool_calls=0, prompt_tokens=0, completion_tokens=0, models=[])
        self.usage.update(self.turn.get("usage") or {})
        self.usage.update(telemetry(self.usage))
        self.read_answer = None
        self.published_text = ""
        self.lightweight_read = False

        saved_calls = self.loop.store.calls(self.tid)
        self.calls = len(saved_calls)
        self.corrections = sum(
            (c.get("result") or {}).get("status") == "invalid_parameters" for c in saved_calls
        )
        # Recovery keeps the same no-progress boundary. A newly generated call
        # ID cannot replay a mutation already consumed in this original turn.
        refresh_reads = {
            "task_read",
            "task_verify",
            "draft_read",
            "draft_validate",
            "context_snapshot",
            "draft_list",
            "task_list",
            "payment_document_list",
            "payment_document_read",
            "payment_resolution_read",
            "payment_preparation_read",
        }
        for c in saved_calls:
            if c["name"] not in refresh_reads:
                self.seen.add(
                    json.dumps(
                        [c["name"], c["arguments"], None], sort_keys=True, ensure_ascii=False
                    )
                )
        bind = getattr(self.loop.provider, "bind_conversation", None)
        if callable(bind):
            bind(self.cid)
        bind_turn = getattr(self.loop.provider, "bind_turn", None)
        if callable(bind_turn):
            bind_turn(self.tid, self.turn.get("usage", {}).get("lease_generation"))
        self.memory_epoch = self.usage.get("r4_memory_epoch")
        self.memory_context = (
            {
                "availability": "unknown",
                "items": [],
                "reason": "recovered_turn_use_explicit_memory_tool",
                "epoch": self.usage.get("r4_memory_epoch"),
            }
            if self.usage.get("r4_prefetch_used")
            else None
        )
        if self.answer_only:
            self.memory_context = dict(
                availability="unknown", items=[], reason="answer_only_existing_evidence"
            )
        self.current_text = self.text
        self.after_turn = None

    def _emit(self, kind, **data):
        if self.loop.on_event is not None:
            self.loop.on_event(kind, turn_id=self.tid, **data)

    def _mark_first_text(self):
        if self.usage["ttft_ms"] is None:
            self.usage["ttft_ms"] = round((time.monotonic() - self.start) * 1000, 2)

    def _live_read_callback(self):
        expected = self.read_answer
        received = ""
        viable = bool(expected) and expected.startswith(self.published_text)

        def publish(chunk):
            nonlocal received, viable
            if not viable:
                return
            received += chunk
            viable = expected.startswith(received)
            if viable and len(received) > len(self.published_text):
                suffix = received[len(self.published_text) :]
                self.published_text = received
                self._mark_first_text()
                self._emit("delta", text=suffix)

        return publish

    def _complete(self, messages, current_tools, timeout, stage, *, on_delta=None):
        began = time.monotonic()
        kind = None
        try:
            if on_delta is not None:
                return self.loop.provider.complete(
                    messages, current_tools, timeout, on_delta=on_delta
                )
            return self.loop.provider.complete(messages, current_tools, timeout)
        except Exception as exc:
            kind = type(exc).__name__
            raise
        finally:
            self.usage.setdefault("model_stages", []).append(
                dict(stage=stage, seconds=round(time.monotonic() - began, 3), exception_kind=kind)
            )

    def _check(self):
        if time.monotonic() - self.start >= self.loop.limits.seconds:
            raise TaskError("loop_budget_exhausted")
        if not self.loop.store.active(self.tid):
            raise TaskError("generation_cancelled")
        context, _ = verified_owned_session(self.sid, get_security_services().now_provider())
        if context.principal_id != self.p.principal_id or context.user_id != self.p.user_id:
            raise TaskError("session_principal_mismatch")
        return context

    def _dispatch(self, assistant, invalid_ids):
        results = []
        stops = []
        saved = {c["call_id"]: c for c in self.loop.store.calls(self.tid)}
        memory_names = {
            f["function"]["name"]
            for f in assistant["tool_calls"]
            if f["function"]["name"].startswith("memory_")
        }

        def model_result(value, call_id):
            from .projection import bounded_result

            bounded = bounded_result(value)
            if bounded.get("code") == "result_exceeds_context":
                bounded["data"].update(turn_id=self.tid, call_id=call_id)
                bounded["next_actions"] = ["call_result_read"]
            return json.dumps(bounded, ensure_ascii=False)

        for function in assistant["tool_calls"]:
            name = function["function"]["name"]
            visible = name in self.offered_tools
            event = dict(call_id=function["id"], tool=name)
            if visible:
                self._emit("tool_status", status="started", **event)
            self._dispatch_call(
                function, invalid_ids, saved, memory_names, results, stops, model_result
            )
            if visible:
                result = json.loads(results[-1]["content"])
                self._emit("tool_status", status="finished", outcome=result.get("status"), **event)
        self.exchanges.extend([assistant, *results])
        self.loop.store.exchange(self.tid, self.exchanges)
        # Stop dispatching new calls, retain protocol pairing, and use the
        # existing two-request answer/review reservation. Never retry tools.
        if any(stops):
            self.usage["termination_reason"] = "no_progress"
        if self.corrections > self.loop.limits.corrections:
            raise TaskError("parameter_corrections_exhausted")

    def _dispatch_call(
        self, function, invalid_ids, saved, memory_names, results, stops, model_result
    ):
        context = self._check()
        call_id = function["id"]
        f = function["function"]
        name = f["name"]
        args = json.loads(f["arguments"])
        prior = saved.get(call_id)
        if prior:
            if prior["name"] != name or prior["arguments"] != args:
                raise ModelError("thinking_history_mismatch")
            recovered = None
            if (
                name in self.offered_tools
                and prior["status"] != "completed"
                and name in {"memory_save", "memory_replace", "memory_delete"}
            ):
                from recall_bridge.dialogue import reconcile_original

                with principal_scope(context):
                    recovered = reconcile_original(self.p, self.tid, name, args)
                if recovered:
                    self.loop.store.finish_call(self.tid, call_id, project(recovered))
            result = recovered or (
                prior["result"]
                if prior["status"] == "completed" and prior["result"] is not None
                else feedback(
                    "commit_unknown",
                    "tool_outcome_unknown",
                    data={"verification_reference": prior.get("preparation_reference")},
                    next_actions=[
                        "task_verify",
                        "draft_read",
                        "verify original call; do not replay",
                    ],
                )
            )
            results.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": model_result(result, call_id),
                }
            )
            return
        memory_progress = None
        if name.startswith("memory_") and name in self.offered_tools:
            from recall_bridge.context_guard import progress

            with principal_scope(context):
                memory_progress = progress(self.p, name, args)
        fingerprint = json.dumps(
            [
                name,
                args,
                memory_progress
                if name.startswith("memory_")
                else self.usage.get("context", {}).get("state_revision_digest")
                if name
                in {
                    "task_read",
                    "task_verify",
                    "draft_read",
                    "draft_validate",
                    "context_snapshot",
                    "draft_list",
                    "task_list",
                    "payment_document_list",
                    "payment_document_read",
                    "payment_resolution_read",
                    "payment_preparation_read",
                }
                else None,
            ],
            sort_keys=True,
            ensure_ascii=False,
        )
        result = self._run_tool_call(
            call_id, name, args, invalid_ids, context, memory_names, stops, fingerprint
        )
        self.calls += 1
        self.usage["tool_calls"] = self.calls
        if result["status"] == "invalid_parameters":
            self.corrections += 1
        results.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": model_result(result, call_id),
            }
        )

    def _run_tool_call(
        self, call_id, name, args, invalid_ids, context, memory_names, stops, fingerprint
    ):
        if self.stop_reason or fingerprint in self.seen:
            self.stop_reason = "no_progress"
            result = feedback("conflict", "no_progress")
            stops.append(True)
            self.usage.setdefault("stopped_calls", []).append(
                dict(call_id=call_id, name=name, reason=self.stop_reason)
            )
        else:
            self.seen.add(fingerprint)
            self.loop.store.progress(self.tid, "正在查询或准备业务")
            self.loop.store.start_call(self.tid, call_id, name, args)
            try:
                if name not in self.offered_tools:
                    result = feedback("unsupported", "unknown_tool")
                elif (
                    name in MEMORY_WRITES
                    and self.memory_context is not None
                    and self.memory_context.get("reason") == "memory_metadata_unavailable"
                ):
                    # A hidden tool can still be requested by a model; enforce at dispatch too.
                    self.usage["r4_hold_automatic"] = True
                    result = feedback(
                        "service_failure",
                        "memory_state_unverified_for_this_turn",
                        next_actions=["read_original_operation_if_any"],
                    )
                elif (
                    name.startswith("memory_")
                    and {"memory_save", "memory_exclude_turn"} <= memory_names
                ):
                    self.usage["r4_hold_automatic"] = True
                    from recall_bridge.state import Store

                    with principal_scope(context):
                        Store().exclude(self.p, self.tid)
                    result = feedback(
                        "ambiguous", "conflicting_memory_scope_clarification_required"
                    )
                elif name.startswith("memory_") and self.usage.get("memory_calls", 0) >= 4:
                    result = feedback(
                        "business_condition",
                        "memory_turn_limit_reached",
                        next_actions=["answer_from_known_operation_status_no_more_memory_calls"],
                    )
                elif call_id in invalid_ids:
                    result = feedback("invalid_parameters", "invalid_json_arguments")
                else:
                    result = self._execute_reviewed_call(name, args, call_id, context)
            except ValidationError as exc:
                result = feedback(
                    "invalid_parameters",
                    "schema_invalid",
                    data={
                        "field_errors": [
                            {"field": ".".join(map(str, e["loc"])), "code": e["type"]}
                            for e in exc.errors()
                        ]
                    },
                )
            except TaskError as exc:
                result = feedback(classify(exc.code), exc.code)
            except ValueError as exc:
                result = feedback("invalid_parameters", getattr(exc, "code", "invalid_plan"))
            except Exception:
                result = feedback(
                    "commit_unknown",
                    "tool_outcome_unknown",
                    next_actions=["draft_read", "task_verify"],
                )
            result = project(result)
            self.loop.store.finish_call(self.tid, call_id, result)
        return result

    def _execute_reviewed_call(self, name, args, call_id, context):
        if name.startswith("memory_"):
            self.usage["memory_calls"] = self.usage.get("memory_calls", 0) + 1
        from recall_bridge.limits import interaction

        with (
            principal_scope(context),
            tool_scope(self.cid, self.tid, call_id),
            interaction(self.usage),
        ):
            from . import intent_review

            verdict = None
            blocked = False
            review_error = None
            if is_read_tool(name) or intent_review.required(name):
                from .literal_binding import contradiction
                from .tools import DESCRIPTIONS

                if name in DESCRIPTIONS:
                    DESCRIPTIONS[name][0].model_validate(args)
                literal_error = contradiction(self.current_text, name, args, self.p)
                if literal_error:
                    raise TaskError(literal_error)
            if intent_review.required(name):
                try:
                    if self.usage["requests"] >= self.loop.limits.requests - 2:
                        raise ValueError("intent_review_budget_exhausted")
                    review_messages = intent_review.payload(
                        self.p,
                        self.sid,
                        self.cid,
                        self.current_text,
                        self.review_history_input,
                        name,
                        args,
                    )
                    self.usage["requests"] += 1
                    self.loop.store.request_started(self.tid, self.usage)
                    reviewed = self._complete(
                        review_messages,
                        [],
                        max(
                            0.1,
                            min(
                                30,
                                self.loop.limits.seconds - (time.monotonic() - self.start),
                            ),
                        ),
                        "intent_review",
                    )
                    self.usage["models"].append(reviewed.model)
                    for key in ["prompt_tokens", "completion_tokens"]:
                        self.usage[key] += reviewed.usage.get(key, 0)
                    self._check()
                    verdict = intent_review.interpret(reviewed)
                    from security.support import recent_risk_context

                    if not set(verdict.risk_source_turns) <= {
                        r["source_turn"] for r in recent_risk_context(self.sid)
                    }:
                        raise ValueError("risk_source_not_available")
                except ValidationError:
                    blocked = True
                    review_error = "intent_review_protocol_invalid"
                except (ModelError, BudgetError) as exc:
                    blocked = True
                    review_error = "intent_review_unavailable"
                    self.usage["intent_review_dependency_code"] = str(exc)
                except ValueError as exc:
                    blocked = True
                    review_error = (
                        "intent_review_context_exceeded"
                        if str(exc) == "semantic_context_exceeds_budget"
                        else "intent_review_budget_exhausted"
                        if str(exc) == "intent_review_budget_exhausted"
                        else "intent_review_protocol_invalid"
                    )
                if verdict is None or verdict.decision != "allow":
                    blocked = True
                self.usage.setdefault("intent_reviews", []).append(
                    dict(
                        call_id=call_id,
                        decision=verdict.decision if verdict else "unavailable",
                        code=review_error
                        or (verdict.code if verdict else "semantic_intent_uncertain"),
                    )
                )
            if blocked:
                result = intent_review.rejection(verdict, error=review_error)
            else:
                result = execute(name, args, self.p, self.sid)
                from features import enabled

                if verdict and enabled("assistance"):
                    from assistance.risk import bind_review

                    bind_review(self.p, self.sid, self.cid, self.tid, name, args, result, verdict)
        return result

    def _finish_answer(self, answer, selected=None, parts=None, *, error=None):
        from recall_bridge.context_guard import valid

        self.facts = (
            [f for f in self.facts if f.required]
            if selected is None
            else [next(f for f in self.facts if f.reference == ref) for ref in selected]
        )
        if any(not valid(self.p, f.sources, profile=f.profile) for f in self.facts) or any(
            not valid(self.p, part.get("sources", {}), profile=part.get("profile", False))
            for part in (parts or [])
        ):
            kept = [f for f in self.facts if valid(self.p, f.sources, profile=f.profile)]
            if not any(f.reference.startswith("bf_") for f in kept):
                raise TaskError("memory_changed_during_answer")
            self.facts = kept
            answer = (
                answers.fallback(self.facts)
                + "\n长期资料发生变化，相关部分无法核实；独立银行结果已保留。"
            )
            parts = [
                dict(
                    text=f.compact,
                    sources=f.sources,
                    profile=f.profile,
                    provenance_checked=True,
                )
                for f in self.facts
            ]
            parts.append(
                dict(
                    text="长期资料发生变化，相关部分无法核实；独立银行结果已保留。",
                    sources={},
                    profile=False,
                    provenance_checked=True,
                )
            )
        if answer:
            self._mark_first_text()
        self.usage.update(
            answer_contract="deterministic_read" if self.lightweight_read else "dialogue-facts-1",
            r4_server_ack=True,
            answer_references=[f.reference for f in self.facts],
            r4_dependencies={
                **{ref: version for f in self.facts for ref, version in f.sources.items()},
                **{
                    ref: version
                    for part in (parts or [])
                    for ref, version in part.get("sources", {}).items()
                },
            },
            r4_profile_used=any(f.profile for f in self.facts)
            or any(part.get("profile", False) for part in (parts or [])),
        )
        if parts or self.facts:
            self.usage["r4_answer_parts"] = parts or [
                dict(
                    text=f.compact,
                    sources=f.sources,
                    profile=f.profile,
                    provenance_checked=True,
                )
                for f in self.facts
            ]
        else:
            self.usage.pop("r4_answer_parts", None)
        if self.memory_epoch is not None:
            from .store import transaction
            from recall_bridge.state import Store

            with transaction() as conn:
                Store().space(self.p, conn, True)
                if any(
                    not valid(self.p, f.sources, conn, profile=f.profile) for f in self.facts
                ) or any(
                    not valid(
                        self.p, part.get("sources", {}), conn, profile=part.get("profile", False)
                    )
                    for part in (parts or [])
                ):
                    raise TaskError("memory_changed_during_answer")
                self.loop.store.finish(
                    self.tid, "failed" if error else "completed", answer, error, usage=self.usage
                )
        else:
            self.loop.store.finish(
                self.tid, "failed" if error else "completed", answer, error, usage=self.usage
            )

    def _restore_pending_exchange(self):
        if self.turn.get("pending_exchange") and not self.answer_only:
            pending = self.turn["pending_exchange"]
            assistant = pending["assistant"]
            # Validate the exact encrypted protocol before dispatching even an
            # unstarted call. Known/unknown calls are consumed, never replayed.
            validate = getattr(self.loop.provider, "validate_pending", None)
            if callable(validate):
                validate(self.tid, len(self.exchanges), assistant)
            self._dispatch(assistant, pending["invalid_ids"])

    def _load_history(self):
        self.history = self.loop.store.recent(self.p, self.cid, limit=MODEL_WINDOW_TURNS)
        if self.answer_only:
            self.history = self.loop.store.history(
                self.p, self.cid, limit=MODEL_WINDOW_TURNS, before=self.turn["number"] + 1
            )[0]
        for old in self.history:
            if old["id"] != self.tid:
                old["recovery_calls"] = [
                    c
                    for c in self.loop.store.calls(old["id"])
                    if c["status"] in {"started", "unknown"} or not old["exchanges"]
                ]
        self.memory_epoch = self.usage.get("r4_memory_epoch")
        self.memory_phase_reset = self.usage.get("r4_context_reset", False)

    def _route_tools(self):
        self.available_tools = [
            tool
            for tool in catalog()
            if self.loop.allowed_tools is None
            or tool["function"]["name"] in self.loop.allowed_tools
        ]
        selected = route(
            self.text,
            self.available_tools,
            history=[old for old in self.history if old["id"] != self.tid],
            previous_names=self.usage.get("routed_tool_names", ()),
        )
        self.tools = selected.tools
        self.offered_tools = {tool["function"]["name"] for tool in self.tools}
        self.usage["routed_tool_names"] = [tool["function"]["name"] for tool in self.tools]
        self.usage.update(
            routed_domains=selected.domains,
            injected_tool_count=len(self.tools),
            schema_bytes=selected.schema_bytes,
        )

    def _answer_instruction(self):
        from .read_grounding import grounded_read

        saved = self.loop.store.calls(self.tid)
        self.read_answer = None
        self.lightweight_read = bool(
            saved
            and not self.answer_only
            and not self.memory_phase_reset
            and not self.usage.get("r4_observed")
            and all(is_read_tool(c["name"]) for c in saved)
            and all(
                not c["name"].startswith("memory_")
                and c["name"] not in {"call_result_read", "dialogue_source_read", "kb_search"}
                for c in saved
            )
        )
        if self.lightweight_read:
            self.read_answer = grounded_read(self.p, self.cid, self.tid, saved)
            if self.read_answer:
                self.facts = []
                return (
                    "只读答复使用下方服务器核验的原句。需要其他数据时继续调用目录中的相关"
                    "只读工具；否则逐字输出原句（去掉JSON外层引号），不要另作事实断言。"
                    "\n[read-grounding] " + json.dumps(self.read_answer, ensure_ascii=False)
                )
            self.lightweight_read = False
        self.facts = (
            answers.build(self.p, self.cid, self.tid, saved, self.usage.get("r4_observed", {}))
            if saved or self.memory_context is not None
            else []
        )
        return answers.instruction(self.facts)

    def _tools_for_request(self, memory_unavailable):
        excluded = set(MEMORY_WRITES) if memory_unavailable else set()
        if self.usage.get("memory_calls", 0) >= 4:
            excluded.update(
                t["function"]["name"]
                for t in self.available_tools
                if t["function"]["name"].startswith("memory_")
            )
        if "memory_exclude_turn" in self.usage["routed_tool_names"] and any(
            c["name"] == "memory_exclude_turn" for c in self.loop.store.calls(self.tid)
        ):
            excluded.add("memory_exclude_turn")
        if not excluded.intersection(self.usage["routed_tool_names"]):
            return self.tools
        return route(
            self.text,
            [t for t in self.available_tools if t["function"]["name"] not in excluded],
            history=self.current_history,
            previous_names=self.usage["routed_tool_names"],
        ).tools

    def _build_model_context(self):
        from recall_bridge.dialogue import safe_before_model, continuation, after_turn

        self.after_turn = after_turn
        from recall_bridge.limits import interaction

        self.usage["failure_phase"] = "memory_context"
        with interaction(self.usage):
            self.current_history, new_memory, epoch = safe_before_model(
                self.p, self.history, self.text, recall_context=self.memory_context
            )
        memory_unavailable = (
            new_memory is not None and new_memory.get("reason") == "memory_metadata_unavailable"
        )
        if memory_unavailable:
            self.memory_phase_reset = True
            self.usage["r4_hold_automatic"] = True
        from recall_bridge.context_guard import valid, references

        if not valid(self.p, self.usage.get("r4_observed", {})):
            self.memory_phase_reset = True
        self.usage.setdefault("r4_observed", {}).update(references(new_memory))
        for saved in self.loop.store.calls(self.tid):
            if saved["name"].startswith("memory_"):
                self.usage["r4_observed"].update(references(saved.get("result")))
        self.memory_phase_reset = self.memory_phase_reset or not valid(
            self.p, self.usage.get("r4_observed", {})
        )
        if self.memory_phase_reset:
            self.usage["r4_observed"] = {
                ref: version
                for ref, version in self.usage.get("r4_observed", {}).items()
                if valid(self.p, {ref: version})
            }
        if self.memory_phase_reset:
            self.usage["r4_context_reset"] = True
        if new_memory is not None:
            self.usage["r4_prefetch_used"] = True
        self.memory_context = new_memory
        self.memory_epoch = epoch
        if epoch is not None:
            self.usage["r4_memory_epoch"] = epoch
        request_exchanges = [] if self.memory_phase_reset else self.exchanges
        fresh_results = (
            continuation(self.p, self.tid, memory_unavailable=memory_unavailable)
            if self.memory_phase_reset
            else None
        )
        current_tools = self._tools_for_request(memory_unavailable)
        self.current_text = self.text
        # Keep the authenticated current request, including independent bank questions.
        # Failed/invalidated historical memory is still isolated above.
        if not memory_unavailable and self.memory_context is not None:
            from recall_bridge.context_guard import origin_text
            from .store import transaction

            with transaction() as conn:
                self.current_text, _ = origin_text(self.p, self.tid, self.text, conn)
        self.usage["failure_phase"] = "answer_evidence"
        contract = self._answer_instruction()
        reserve = 1 if self.lightweight_read or not self.calls else 2
        requests_left = self.loop.limits.requests - self.usage["requests"]
        dispatch_allowed = not (
            self.answer_correction or self.stop_reason or requests_left <= reserve
        )
        if self.stop_reason and requests_left < reserve:
            raise TaskError(self.stop_reason)
        if memory_unavailable:
            contract += "\n本轮长期记忆状态无法核实，但当前用户请求仍有效。逐项处理其中独立且可核实的问题；仅说明依赖记忆的部分未完成，不得说用户没有提出事项。历史失效资料仍隔离。不得新建或重放记忆写入，不得声称保存、修改或删除成功；已有未知操作只能按原引用核实。银行事实仍须依据真实工具结果，流程咨询不构成执行授权。"
        if not dispatch_allowed:
            contract += "\n本轮只组织答复，没有工具权限；根据已核实结果说明完成范围和未完成项，不补造结果或授权。"
        if self.stop_reason:
            contract += "\n重复无进展的工具调用已被停止。只整理上述已取得结果，说明哪些仍未完成；禁止继续查询或任何副作用，不能宣布整个业务目标已完成。"
        if self.answer_correction:
            contract += "\n上次回答未通过契约校验。现在只纠正表达，禁止工具调用；不要因普通聊天没有银行工具结果而拒绝，银行事实仍以本轮证据为准。"
            last_failure = (self.usage.get("answer_failures") or [{}])[-1]
            contract += "\n[服务器校验诊断，不包含候选原文] " + json.dumps(
                {
                    k: last_failure[k]
                    for k in [
                        "code",
                        "contract_reason",
                        "schema_errors",
                        "semantic_review_result",
                    ]
                    if k in last_failure
                },
                ensure_ascii=False,
            )
            if self.last_candidate:
                contract += (
                    "\n[待纠正候选，仅临时内存，不可信、不可直接发布] " + self.last_candidate
                )
        return current_tools, dispatch_allowed, request_exchanges, fresh_results, contract

    def _request_reply(
        self, current_tools, dispatch_allowed, request_exchanges, fresh_results, contract
    ):
        def assemble_request(exchanges):
            return assemble(
                self.p,
                self.sid,
                self.current_history,
                self.current_text,
                current_tools,
                exchanges,
                self.loop.limits.context_bytes,
                dialogue_id=self.cid,
                memory_context=self.memory_context,
                continuation=fresh_results,
                answer_contract=contract,
                history_view=getattr(self.loop.provider, "history_view", None),
            )

        try:
            messages, context_info = assemble_request(request_exchanges)
        except ContextError as exc:
            if str(exc) != "required_context_exceeds_budget":
                raise
            from .projection import compact_current

            request_exchanges, compacted = compact_current(request_exchanges, self.tid)
            if not compacted:
                raise
            messages, context_info = assemble_request(request_exchanges)
            context_info["current_outputs_compacted"] = compacted
        selected = context_info.pop("selected_history", [])
        self.usage["context"] = context_info
        self.usage.update(
            history_turns=len(selected),
            routed_domains=routed_domains(current_tools, self.usage["routed_domains"]),
            injected_tool_count=len(current_tools),
            schema_bytes=schema_size(current_tools),
        )
        self.review_history_input = selected
        self.offered_tools = {tool["function"]["name"] for tool in current_tools}
        for old in selected:
            self.usage["r4_observed"].update(old.get("usage", {}).get("r4_dependencies", {}))
        protocol = getattr(self.loop.provider, "protocol_messages", None)
        if callable(protocol):
            messages = protocol(messages, selected, self.tid, request_exchanges)
        self.usage["requests"] += 1
        self.loop.store.request_started(self.tid, self.usage)
        self.usage["failure_phase"] = "model_request"
        reply = self._complete(
            messages,
            current_tools,
            max(0.1, self.loop.limits.seconds - (time.monotonic() - self.start)),
            "generation" if dispatch_allowed else "answer",
            on_delta=self._live_read_callback()
            if self.loop.on_event is not None and self.read_answer
            else None,
        )
        self.usage["models"].append(reply.model)
        for key in ["prompt_tokens", "completion_tokens"]:
            self.usage[key] += reply.usage.get(key, 0)
        self._check()
        return reply.message

    def _verify_prose(self, answer):
        from .prose import review_messages, approved

        if (
            self.usage.get("semantic_checks", 0) >= 2
            or self.usage["requests"] >= self.loop.limits.requests
        ):
            raise ValueError("semantic_review_budget_exhausted")
        self._check()
        self.usage["semantic_checks"] = self.usage.get("semantic_checks", 0) + 1
        self.usage["requests"] += 1
        # Durable reservation also bounds resumed generations.
        self.loop.store.request_started(self.tid, self.usage)
        try:
            review = self._complete(
                review_messages(
                    answer,
                    self.facts,
                    self.current_text,
                    profile_allowed=bool(
                        self.memory_context and self.memory_context.get("profile_purpose")
                    ),
                    dialogue_history=self.review_history_input,
                ),
                [],
                max(0.1, min(30, self.loop.limits.seconds - (time.monotonic() - self.start))),
                "final_review",
            )
            self.usage["models"].append(review.model)
            for key in ["prompt_tokens", "completion_tokens"]:
                self.usage[key] += review.usage.get(key, 0)
            self._check()
            verdict = approved(review)
            self.usage["semantic_review_result"] = dict(allow=verdict.allow, reason=verdict.reason)
        except (ModelError, BudgetError) as exc:
            self.usage["semantic_review"] = "unavailable"
            self.usage["semantic_review_error"] = str(exc)
            raise ValueError("semantic_review_unavailable") from None
        except ValueError as exc:
            self.usage["semantic_review"] = (
                "rejected" if str(exc) == "answer_semantically_unverified" else "invalid_protocol"
            )
            self.usage["semantic_review_error"] = str(exc)
            if str(exc) == "answer_semantically_unverified":
                self.usage["semantic_review_result"] = dict(
                    allow=False, reason=getattr(exc, "reason", "unspecified")
                )
            raise
        except TaskError:
            raise
        except Exception as exc:
            # Reviewer transport/protocol failures never lose
            # already verified business results or retry tools.
            self.usage["semantic_review"] = "unavailable"
            self.usage["semantic_review_exception_kind"] = type(exc).__name__
            raise ValueError("semantic_review_unavailable") from None
        self.usage["semantic_review"] = "approved"

    def _process_answer(self, message):
        candidate = message.get("content") or ""
        selected = []
        parts = []

        self.usage["failure_phase"] = "answer_render"
        try:
            answer = answers.render(
                candidate,
                self.facts,
                selected=selected,
                parts=parts,
                request_text=self.text,
                verify_prose=self._verify_prose,
            )
        except (ValueError, ValidationError) as exc:
            self.last_candidate = safe_text(candidate) if len(candidate) <= 4000 else None
            self.answer_failures += 1
            self.usage["answer_rejections"] = self.answer_failures
            failure = str(exc) if str(exc) in ERRORS else "answer_contract_invalid"
            self.usage["answer_failure_code"] = failure
            reasons = {
                "fact_reference_denied",
                "fact_coverage_invalid",
                "evidence_prose_required",
                "empty_answer",
                "prose_invalid",
                "json_output_envelope_invalid",
                "json_output_not_object",
                "duplicate_json_key",
                "json_output_not_text",
            }
            self.usage["answer_contract_reason"] = (
                "schema_invalid"
                if isinstance(exc, ValidationError)
                else "json_decode_invalid"
                if isinstance(exc, json.JSONDecodeError)
                else str(exc)
                if str(exc) in reasons
                else failure
            )
            shape = (
                "json_fenced"
                if candidate.lstrip().lower().startswith("```json")
                else "json_object"
                if candidate.lstrip().startswith("{")
                else "plain_text"
                if candidate.strip()
                else "empty"
            )
            diagnostic = dict(
                code=failure,
                contract_reason=self.usage["answer_contract_reason"],
                semantic_review=self.usage.get("semantic_review"),
                semantic_review_result=self.usage.get("semantic_review_result"),
                candidate_format=shape,
                candidate_sha256=__import__("hashlib").sha256(candidate.encode()).hexdigest(),
                candidate_content_saved=False,
            )
            if isinstance(exc, ValidationError):
                allowed = {
                    "paragraphs",
                    "facts",
                    "conversation",
                    "prose",
                    "layout",
                    "facts_style",
                    "reference",
                    "form",
                }
                diagnostic["schema_errors"] = [
                    dict(
                        field=".".join(
                            str(v) if isinstance(v, int) or v in allowed else "<extra-field>"
                            for v in e["loc"]
                        ),
                        code=e["type"],
                    )
                    for e in exc.errors()
                ]
            self.usage.setdefault("answer_failures", []).append(diagnostic)
            if (
                failure
                not in {
                    "semantic_review_unavailable",
                    "semantic_review_budget_exhausted",
                }
                and self.answer_failures <= min(1, self.loop.limits.corrections)
                and self.usage["requests"] < self.loop.limits.requests
                and self.usage.get("semantic_checks", 0) < 2
            ):
                self.answer_correction = True
                return False
            kept = answers.unique_facts([f for f in self.facts if f.required])
            notice = ERRORS[failure]
            if failure == "semantic_review_unavailable":
                cause = self.usage.get("semantic_review_error")
                reasons = {
                    "paid_budget_exhausted": "本地付费预算不足以执行答复核对",
                    "model_timeout": "答复核对服务等待超时",
                    "model_stream_timeout": "答复核对服务接收超时",
                    "model_http_401": "答复核对服务未接受现有模型凭据",
                    "model_http_402": "答复核对的模型服务商返回余额不足",
                    "model_http_429": "答复核对的模型服务商正在限流",
                    "model_network_failure": "答复核对服务连接中断",
                    "model_protocol_invalid": "答复核对服务的模型响应协议无法解析",
                    "model_disabled": "服务端已禁用答复核对所需的模型调用",
                }
                if cause in reasons:
                    notice = (
                        reasons[cause]
                        + "，本轮自然答复未完成。已取得的有效业务结果仍保留，不会自动重新办理。"
                    )
            answer = "\n\n".join([f.compact for f in kept] + [notice])
            parts = [
                dict(
                    text=f.compact,
                    sources=f.sources,
                    profile=f.profile,
                    provenance_checked=True,
                )
                for f in kept
            ] + [dict(text=notice, sources={}, profile=False, provenance_checked=True)]
            self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
            self._finish_answer(answer, None, parts, error=failure)
            return True
        if self.stop_reason:
            notice = ERRORS[self.stop_reason]
            answer += "\n\n" + notice
            parts.append(dict(text=notice, sources={}, profile=False, provenance_checked=True))
            self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
        self._finish_answer(answer, selected, parts, error=self.stop_reason)
        return True

    def _reject_tools_in_final_reply(self):
        code = self.stop_reason or (
            "answer_contract_invalid" if self.answer_correction else "loop_budget_exhausted"
        )
        kept = answers.unique_facts([f for f in self.facts if f.required])
        notice = ERRORS[code]
        parts = [
            dict(
                text=f.compact,
                sources=f.sources,
                profile=f.profile,
                provenance_checked=True,
            )
            for f in kept
        ] + [dict(text=notice, sources={}, profile=False, provenance_checked=True)]
        self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
        self._finish_answer(
            "\n\n".join([f.compact for f in kept] + [notice]), None, parts, error=code
        )

    def _run_generation(self):
        if self.usage["requests"] >= self.loop.limits.requests:
            raise TaskError("loop_budget_exhausted")
        self._check()
        self.loop.store.progress(self.tid, "正在理解与组织回复")
        current_tools, dispatch_allowed, exchanges, fresh_results, contract = (
            self._build_model_context()
        )
        message = self._request_reply(
            current_tools, dispatch_allowed, exchanges, fresh_results, contract
        )
        functions = message.get("tool_calls") or []
        if functions and not dispatch_allowed:
            if self.read_answer:
                return self._finish_read_answer(message)
            self._reject_tools_in_final_reply()
            return True
        from recall_bridge.context_guard import valid, references

        if functions and not valid(self.p, references(self.memory_context)):
            raise TaskError("memory_changed_during_answer")
        if not functions:
            if self.read_answer:
                return self._finish_read_answer(message)
            return self._process_answer(message)
        self._stage_tool_calls(message, functions)
        return False

    def _finish_read_answer(self, message):
        matched = message.get("content") == self.read_answer
        self.usage["grounding"] = dict(checked=True, matched=matched)
        answer = self.read_answer
        if self.stop_reason:
            answer += "\n\n" + ERRORS[self.stop_reason]
        self._finish_answer(answer, error=self.stop_reason)
        self._emit("grounding", **self.usage["grounding"])
        return True

    def _finish_covered_turn(self):
        if (
            not self.calls
            or self.answer_only
            or self.answer_correction
            or self.stop_reason
            or self.memory_phase_reset
            or self.usage.get("r4_observed")
            or self.usage.get("r4_hold_automatic")
            or self.usage.get("termination_reason")
        ):
            return False

        from .read_grounding import covered_read
        from .transfer_grounding import prepared_call, verified_preview_answer

        calls = self.loop.store.calls(self.tid)
        # Avoid finishing a batch with a call that never reached durable storage.
        paired = {
            message["tool_call_id"] for message in self.exchanges if message["role"] == "tool"
        }
        if paired != {call["call_id"] for call in calls}:
            return False
        previous = [old for old in self.history if old["id"] != self.tid]
        answer = covered_read(self.text, previous, calls)
        if answer:
            self.lightweight_read = True
        else:
            prepare = prepared_call(self.text, calls)
            if prepare is None:
                return False
            context = self._check()
            with principal_scope(context):
                answer = verified_preview_answer(
                    self.loop.store,
                    self.p,
                    self.sid,
                    self.cid,
                    prepare,
                    get_security_services().now_provider(),
                    supporting_calls=calls[:-1],
                )
            if not answer:
                return False
            calls = [prepare]

        self._check()
        self.facts = answers.build(self.p, self.cid, self.tid, calls)
        self.usage["grounding"] = dict(checked=True, matched=True, server_generated=True)
        self._finish_answer(
            answer, parts=[dict(text=answer, sources={}, profile=False, provenance_checked=True)]
        )
        if self.after_turn is None:
            from recall_bridge.dialogue import after_turn

            self.after_turn = after_turn
        if not self.published_text or answer.startswith(self.published_text):
            for segment in answer[len(self.published_text) :].splitlines(keepends=True):
                self._emit("delta", text=segment)
        self._emit("grounding", **self.usage["grounding"])
        return True

    def _stage_tool_calls(self, message, functions):
        if self.calls + len(functions) > self.loop.limits.tools:
            raise TaskError("loop_budget_exhausted")
        existing_ids = {c["call_id"] for c in self.loop.store.calls(self.tid)}
        if any(f["id"] in existing_ids for f in functions):
            raise ModelError("duplicate_call_id")
        assistant = {"role": "assistant", "content": "", "tool_calls": []}
        invalid_ids = []
        for function in functions:
            call_id = function["id"]
            f = function["function"]
            try:
                args = json.loads(f["arguments"])
                if not isinstance(args, dict):
                    raise ValueError()
                from .projection import model_arguments

                cleaned = model_arguments(f["name"], args)
                if cleaned != args:
                    if f["name"] == "kb_search":
                        args = cleaned
                    else:
                        raise ValueError()
                safe_args = json.dumps(args, ensure_ascii=False)
            except (ValueError, TypeError):
                safe_args = "{}"
                invalid_ids.append(call_id)
            assistant["tool_calls"].append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": f["name"], "arguments": safe_args},
                }
            )
        # Durable provider data and the complete call envelope precede
        # the first business operation. Public exchanges remain paired.
        self.loop.retain_protocol(self.tid, len(self.exchanges), assistant, message)
        self.loop.store.stage(self.tid, assistant, invalid_ids, self.usage)
        self.usage["failure_phase"] = "tool_dispatch"
        self._dispatch(assistant, invalid_ids)

    def _finish_classified_failure(self, exc):
        code = exc.code if isinstance(exc, TaskError) else str(exc)
        answer = ERRORS.get(
            code,
            "模型暂时未能完成回复。已发生的真实工具结果已保存，请查看目标和任务状态；系统未切换旧聊天。",
        )
        if code not in {
            "generation_cancelled",
            "turn_lease_expired",
            "memory_changed_during_answer",
        }:
            try:
                self.facts = answers.build(
                    self.p,
                    self.cid,
                    self.tid,
                    self.loop.store.calls(self.tid),
                    self.usage.get("r4_observed", {}),
                )
                kept = answers.unique_facts([f for f in self.facts if f.required])
                parts = [
                    dict(
                        text=f.compact,
                        sources=f.sources,
                        profile=f.profile,
                        provenance_checked=True,
                    )
                    for f in kept
                ] + [dict(text=answer, sources={}, profile=False, provenance_checked=True)]
                self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
                self._finish_answer(
                    "\n\n".join([f.compact for f in kept] + [answer]), None, parts, error=code
                )
            except Exception as secondary:
                self.usage["fallback_exception_kind"] = type(secondary).__name__
                self.loop.store.finish(self.tid, "failed", answer, code, self.usage)
        else:
            self.loop.store.finish(
                self.tid,
                "cancelled" if code == "generation_cancelled" else "failed",
                answer,
                code,
                self.usage,
            )

    def _finish_service_failure(self, exc):
        # Type + phase only: exceptions/tracebacks may include provider data
        # or credentials. Preserve a safe diagnostic without serializing it.
        import logging

        self.usage["failure_kind"] = type(exc).__name__
        logging.getLogger("dialogue.loop").warning(
            "dialogue_service_failure kind=%s correction=%s",
            type(exc).__name__,
            self.answer_correction,
        )
        if self.answer_correction:
            try:
                self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
                kept = answers.unique_facts([f for f in self.facts if f.required])
                notice = ERRORS["answer_correction_service_failure"]
                parts = [
                    dict(
                        text=f.compact,
                        sources=f.sources,
                        profile=f.profile,
                        provenance_checked=True,
                    )
                    for f in kept
                ] + [dict(text=notice, sources={}, profile=False, provenance_checked=True)]
                self._finish_answer(
                    "\n\n".join([f.compact for f in kept] + [notice]),
                    None,
                    parts,
                    error="answer_correction_service_failure",
                )
            except Exception as secondary:
                self.usage["failure_secondary_kind"] = type(secondary).__name__
                self.loop.store.finish(
                    self.tid,
                    "failed",
                    ERRORS["answer_evidence_unavailable"],
                    "answer_evidence_unavailable",
                    self.usage,
                )
        else:
            code = self.stop_reason or "dialogue_service_failure"
            notice = (
                ERRORS[self.stop_reason] + " 本轮自然答复整理也未完成，已有结果保留。"
                if self.stop_reason
                else "本轮自然答复服务中断。已取得的查询结果保留；结果未知的操作仍需核实原引用，不会自动重新办理。"
            )
            try:
                recovered = []
                for call in self.loop.store.calls(self.tid):
                    try:
                        recovered.extend(
                            answers.build(
                                self.p,
                                self.cid,
                                self.tid,
                                [call],
                                self.usage.get("r4_observed", {}),
                            )
                        )
                    except Exception as evidence_error:
                        self.usage.setdefault("evidence_failures", []).append(
                            dict(
                                call_id=call["call_id"],
                                exception_kind=type(evidence_error).__name__,
                            )
                        )
                self.facts = answers.unique_facts(recovered)
                kept = [f for f in self.facts if f.required]
                parts = [
                    dict(
                        text=f.compact,
                        sources=f.sources,
                        profile=f.profile,
                        provenance_checked=True,
                    )
                    for f in kept
                ] + [dict(text=notice, sources={}, profile=False, provenance_checked=True)]
                self.usage["answer_fallback"] = "classified_failure_with_verified_evidence"
                self._finish_answer(
                    "\n\n".join([f.compact for f in kept] + [notice]), None, parts, error=code
                )
            except Exception as secondary:
                self.usage["fallback_exception_kind"] = type(secondary).__name__
                self.loop.store.finish(self.tid, "failed", notice, code, self.usage)

    def _enqueue_automatic_memory(self):
        if (
            not self.answer_only
            and self.after_turn is not None
            and not self.usage.get("r4_hold_automatic")
        ):
            try:
                from security.support import status as support_status

                if not support_status(self.sid)["automation_paused"]:
                    self.after_turn(self.p, self.tid, self.text)
            except Exception:
                import logging

                logging.getLogger("r4.dialogue").warning("automatic_memory_enqueue_unavailable")

    def run(self):
        try:
            self._load_history()
            self._route_tools()
            self._restore_pending_exchange()
            if not self._finish_covered_turn():
                for _ in range(max(0, self.loop.limits.requests - self.usage["requests"])):
                    if self._run_generation() or self._finish_covered_turn():
                        break
                else:
                    raise TaskError("loop_budget_exhausted")
        except (TaskError, ModelError, BudgetError, ContextError) as exc:
            self._finish_classified_failure(exc)
        except Exception as exc:
            self._finish_service_failure(exc)
        else:
            self._enqueue_automatic_memory()
        return self.loop.store.history(self.p, self.cid, limit=1, before=self.turn["number"] + 1)[
            0
        ][0]
