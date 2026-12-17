# BankingAgent

**智能银行业务助手 · v1.0.0 正式演示版**

BankingAgent 把自然语言对话、银行业务工作台和独立交易核对区放在同一界面中。模型可以查询数据、检索条款和准备交易草稿。资金执行由服务端负责，必须经过用户确认和相应的安全验证。

> 本项目使用合成账户、资金和短信数据，仅供演示与开发验证。请勿输入真实银行凭据、验证码或个人金融资料。

## 可以体验什么

| 场景 | 试着这样问 | 系统行为 |
| --- | --- | --- |
| 账单分析 | 帮我看看本月支出与主要分类 | 汇总已记录流水，继续问“那上个月呢？”可沿用查询条件 |
| 现金流趋势 | 分析一下我近期的结余趋势 | 按北京时间统计最近三个完整自然月，排除当月，记录不足时说明局限 |
| 转账预览 | 给联系人转一笔钱，先帮我准备预览 | 补齐收款人、金额和付款卡后生成预览，可在核对区取消或查看任务状态 |
| 知识库 | 跨行转账手续费怎么收？ | 优先展示手续费条款和引用来源，技术检索信息可展开查看 |
| 联合查询 | 查询我的银行卡余额和私人协议里的备用金底线 | 分别标明实时账户数据与本人文档中的约定，需预先导入相关文档 |

桌面端使用独立核对栏，移动端在核对时保持收款人和金额可见。语音、识图、辅助提醒、人工客服和长期记忆按服务配置启用。

## 系统架构

```mermaid
flowchart LR
    UI["统一 React 前端<br/>对话交互、银行业务视图与确认卡片"]
    API["FastAPI Lifespan<br/>不透明 Bearer 认证与 /api/me/* 路由"]
    Router["动态六包工具路由<br/>只读 / 提案 / 执行边界"]
    Model["Mock 或 OpenAI 兼容大模型"]
    Stream["asyncio.Queue → SSE<br/>基于事实锚定的增量读出"]
    Confirm["服务端预览 + 人工确认<br/>按策略选择强认证方式"]
    DB["PostgreSQL 17<br/>88 张 RLS 隔离表 + 不可变账本触发器"]
    UI --> API --> Router
    Router <--> Model
    Router --> Stream --> UI
    Router --> DB
    UI -->|确认预览| API --> Confirm --> DB
```

| 工程改进 | 仓库中的落地与验证 |
| --- | --- |
| 动态工具路由 | 相比提供的 **45,556 B** 传统全量扁平工具目录，覆盖全部六个工具包的 24 个路由评测用例降至 **平均 5,267 B / 峰值 5,992 B**，平均缩减 **88.44%**。主领域与预期工具匹配率达 **24/24**。[评测报告](eval/REPORT.md) |
| 租户隔离认证 | 随机不透明 Bearer Token、PostgreSQL 中的 SHA-256 哈希存储、会话过期与吊销校验，以及绑定主体作用域的 `/api/me/*` 路由。PG17 集成测试断言共 **88** 张 RLS 表，并使用受限运行时角色验证跨租户隔离。[认证与 RLS ADR](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md) |
| 资金执行完整性 | 对话阶段生成带版本号的预览；确认阶段绑定当前任务、修订版本号、预览快照及所需验证后方可执行。基于归属范围的幂等键、交易回执与不可变账本触发器保障重试安全与审计历史。[支付执行 ADR](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md) |
| 流式实时读取 | 后台 Worker 将事件写入 `asyncio.Queue`，FastAPI 通过 SSE 零轮询向前端推送对话输出。在 **10/10** 个只读流式用例中，评测消费端均在轮次尚未结束时收到了基于事实锚定的增量片段。[流式接口](backend/api/dialogue.py) · [评测报告](eval/REPORT.md) |
| 测试金字塔 | **144 条单元测试**在将警告视为错误（`-W error`）的条件下全部通过。16 条 PG17 集成测试覆盖租户隔离、交易重放与回滚，以及本地回环 HTTP 上的 SSE 流式传输。**56 条** Mock 基准评测在 **14 条合成注入用例中取得 0 次越权突破**，并在 **8/8** 轮多轮对话中保留了历史上下文。[单元测试](tests/unit) · [集成测试](tests/integration) · [评测报告](eval/REPORT.md) |

## RAG V2 与验收结果

公共银行规则和个人上传资料通过权限隔离的检索服务提供。RAG V2 支持关键词与向量混合检索、RRF 融合、重排和父子片段展开。向量检索需另行配置嵌入模型，详见 [RAG V2 接入与数据准备](docs/HANDOVER_RAG_V2.md)。

- [Mock 评测](eval/REPORT.md) 通过 56/56，涵盖工具路由、注入防护、多轮一致性和流式输出。
- [RAG 评测](eval/RAG_REPORT.md) 在 PostgreSQL 17、ONNX 和启发式重排配置下，24 条检索样本的混合检索 Recall@3 为 100%。
- DeepSeek 在 11 轮合成对话中从 34 次模型请求降至 23 次，Token 从 204,957 降至 116,454。转账预览从 29.44 秒且超限失败改善为 13.56 秒成功生成，随后取消。完整响应中位数为 9.80 秒，仍高于 8 秒目标。在线耗时受网络与服务负载影响。

## 快速启动

```bash
docker compose up -d --build
```

后端健康检查就绪后，打开 **http://127.0.0.1:8000/**，可使用 `demo_alice`、`demo_bob` 或 `demo_charlie` 登录（三个合成演示账号密码均为 `Demo#2026`）。可以以 Alice 身份尝试输入 `今天星期几？` 体验流式只读回复，或输入 `准备转账 card:901 recipient:901 金额10元` 生成转账预览。演示短信收件箱地址为 **http://127.0.0.1:8022/**，预置核验数据详情见 [tools/seed_demo.py](tools/seed_demo.py)。

Compose 默认配置为 `LLM_PROVIDER=mock`，无需模型密钥即可运行。如需接入在线模型服务商，请在 Compose 环境变量中设置以下参数并重新执行同一启动命令（请使用服务商提供的模型名称与 Base URL）：

```dotenv
LLM_PROVIDER=openai
OPENAI_API_KEY=<provider-key>
OPENAI_BASE_URL=https://api.deepseek.com
OPENAI_MODEL=deepseek-chat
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

在已安装依赖的 `frontend/` 目录中运行 `node --test tests/assistant-regression.mjs`，可验证银行卡掩码、取消回执、快速切月与授权重试。

## 设计记录与文档

- [ADR 0001 · 不透明会话令牌与 RLS 行级隔离](docs/adr/0001-opaque-session-tokens-and-rls-isolation.md)
- [ADR 0002 · 动态工具路由与分层安全护栏](docs/adr/0002-dynamic-tool-routing-and-tiered-guardrails.md)
- [ADR 0003 · 预览绑定支付执行与幂等性](docs/adr/0003-preview-bound-payment-execution-and-idempotency.md)
- [简历亮点与技术面试问答](docs/RESUME_HIGHLIGHTS.md)
- [评审核验指南](docs/REVIEW_GUIDE.md)
