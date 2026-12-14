# BankingAgent

BankingAgent 是一个全栈对话式银行业务演示系统，支持账户与账单查询、转账与单据付款准备以及任务追踪等功能。早期竞赛原型验证了核心业务流程；在此基础上完成的工程化重构，将这些流程收敛到租户隔离的 API 之后，大幅压减了每次模型请求携带的工具 Schema 体积，并将授权校验与资金执行迁移到显式的服务端步骤中。Compose 演示环境中的账户、资金与短信数据均为合成数据。

## 系统架构

```mermaid
flowchart LR
    UI["统一 React 前端<br/>对话交互、银行业务视图与确认卡片"]
    API["FastAPI Lifespan<br/>不透明 Bearer 认证与 /api/me/* 路由"]
    Router["动态六包工具路由<br/>只读 / 提案 / 执行边界"]
    Model["Mock 或 OpenAI 兼容大模型"]
    Stream["asyncio.Queue → SSE<br/>基于事实锚定的增量读出"]
    Confirm["服务端预览 + 人工确认<br/>按策略选择强认证方式"]
    DB["PostgreSQL 17<br/>86 张 RLS 隔离表 + 不可变账本触发器"]
    UI --> API --> Router
    Router <--> Model
    Router --> Stream --> UI
    Router --> DB
    UI -->|确认预览| API --> Confirm --> DB
```

| 工程改进 | 仓库中的落地与验证 |
| --- | --- |
| 动态工具路由 | 相比提供的 **45,556 B** 传统全量扁平工具目录，覆盖全部六个工具包的 24 个路由评测用例降至 **平均 5,174 B / 峰值 5,992 B**，平均缩减 **88.64%**。主领域与预期工具匹配率达 **21/24**。[评测报告](eval/REPORT.md) |
| 租户隔离认证 | 随机不透明 Bearer Token、PostgreSQL 中的 SHA-256 哈希存储、会话过期与吊销校验，以及绑定主体作用域的 `/api/me/*` 路由。PG17 集成测试断言共 **86** 张 RLS 表，并使用受限运行时角色验证跨租户隔离。[认证与 RLS ADR](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md) |
| 资金执行完整性 | 对话阶段生成带版本号的预览；确认阶段绑定当前任务、修订版本号、预览快照及所需验证后方可执行。基于归属范围的幂等键、交易回执与不可变账本触发器保障重试安全与审计历史。[支付执行 ADR](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md) |
| 流式实时读取 | 后台 Worker 将事件写入 `asyncio.Queue`，FastAPI 通过 SSE 零轮询向前端推送对话输出。在 **10/10** 个只读流式用例中，评测消费端均在轮次尚未结束时收到了基于事实锚定的增量片段。[流式接口](backend/api/dialogue.py) · [评测报告](eval/REPORT.md) |
| 测试金字塔 | **72 条单元测试**在将警告视为错误（`-W error`）的条件下全部通过。PG17 集成测试覆盖租户隔离、交易重放与回滚，以及本地回环 HTTP 上的 SSE 流式传输。**56 条** Mock 基准评测在 **14 条合成注入用例中取得 0 次越权突破**，并在 **8/8** 轮多轮对话中保留了历史上下文。[单元测试](tests/unit) · [集成测试](tests/integration) · [评测报告](eval/REPORT.md) |

## 快速启动

```bash
docker compose up -d --build
```

后端健康检查就绪后，打开 **http://127.0.0.1:8000/**，可使用 `demo_alice`、`demo_bob` 或 `demo_charlie` 登录（三个合成演示账号密码均为 `Demo#2026`）。可以以 Alice 身份尝试输入 `今天星期几？` 体验流式只读回复，或输入 `准备转账 card:901 recipient:901 金额10元` 生成转账预览。演示短信收件箱地址为 **http://127.0.0.1:8022/**，预置核验数据详情见 [tools/seed_demo.py](tools/seed_demo.py)。

Compose 默认配置为 `LLM_PROVIDER=mock`，无需模型密钥即可运行。如需接入在线模型服务商，请在 Compose 环境变量中设置以下参数并重新执行同一启动命令（请使用服务商提供的模型名称与 Base URL）：

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=<provider-key>
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4.1-mini
```

若使用 DeepSeek，请将 `OPENAI_BASE_URL` 设为 `https://api.deepseek.com` 并填入对应模型 ID；将 `LLM_PROVIDER` 设回 `mock` 即可切回本地模拟模式。[Compose 配置](docker-compose.yml) · [模型适配器](backend/dialogue/provider.py)

## 开发与验证

请在仓库根目录使用 Python 3.11+ 运行以下命令：

```bash
python -m pip install -r requirements.txt pytest ruff
python -m ruff check backend tools tests eval
python -m ruff format --check backend tools tests eval
python -m pytest tests/unit -v -W error
python eval/run_eval.py --mode mock --dataset eval/dataset.jsonl --output eval/REPORT.md
```

前端开发时，请先保持后端运行在 8000 端口，再进入 `frontend/` 目录执行 `npm ci` 与 `npm run dev`；Vite 会在 5173 端口提供 `/ui/` 服务并代理 `/api`。执行 `npm run build` 可构建静态前端产物。若使用本地预置的 PG17 环境，可通过 `python tools/run_integrated.py` 启动整套本地服务。[Vite 配置](frontend/vite.config.ts) · [本地启动器](tools/run_integrated.py)

如需运行 PostgreSQL 集成测试，请将 `TEST_DATABASE_URL` 指向一个已安装 pgvector 且具备建库建角色权限的临时 PG17 实例，然后执行 `python -m pytest tests/integration -v`。[集成测试夹具](tests/integration/conftest.py)

如需使用真实模型运行评测适配器，请在 Shell 中导出模型服务商环境变量后执行 `python eval/run_eval.py --mode openai --output eval/REPORT.openai.md`。该基准测试会向配置的模型发送合成对话与凭据标记，并消耗仓库配置的付费调用预算；仓库内已提交的评测报告测得的是进程内 Mock LLM 的 SSE 延迟。[评测运行器](eval/run_eval.py) · [评测报告](eval/REPORT.md)

## 设计记录与文档

- [ADR 0001 · 不透明会话令牌与 RLS 行级隔离](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md)
- [ADR 0002 · 动态工具路由与分层安全护栏](docs/adr/0002-dynamic-tool-routing-and-tiered-guardrails.md)
- [ADR 0003 · 预览绑定支付执行与幂等性](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md)
- [简历亮点与技术面试问答](docs/RESUME_HIGHLIGHTS.md)
- [评审核验指南](docs/REVIEW_GUIDE.md)
