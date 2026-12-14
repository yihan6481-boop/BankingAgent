# BankingAgent 完整详细版复习提纲

> **整理日期**：2026-12-14 ｜ **适用场景**：项目全貌梳理、技术答辩、面试复盘与后续扩展（RAG / 代码瘦身）

---

## 一、项目全景与 1 条核心铁律

### 1. 一句话定位与核心铁律

- **项目定位**：全栈对话式银行业务 Agent 系统，覆盖 **6 大核心银行业务**（账户与银行卡、账单与收支分析、转账与草稿续接、理财、订阅代扣、缴费单据），配合 **长期记忆、识图记账、独立模拟短信/强认证、反诈提醒、人工坐席、语音输入**，底层基于 **PostgreSQL 17** 与 **React 18**。
- **唯一灵魂铁律**：
  > **AI 只能“查数据”和“打草稿/出预览”，永远不能直接动钱；**
  > **所有动钱或高危操作，必须经过“服务端生成带版本号的预览 → 人类在前端点确认 + 通过强认证 → 后端按版本号与幂等键在 PG 事务中原子执行”。**
- **为什么代码有 6.9 万行**：不是业务逻辑有多复杂，而是为了在银行场景下把防御做厚——**防大模型幻觉、防提示词注入越权、防跨租户串数据、防断网重复扣款**。

### 2. 项目代码规模明细

- **源码总计**：**332 个文件，69,123 行**（非空 62,811 行）：
  - `backend/`：209 文件 / **48,628 行**（`.py` 178 个 46,296 行 + `.sql` 31 个 2,332 行）
  - `frontend/`：88 文件 / **14,749 行**（`.tsx` 47 个 6,808 行 + `.css` 8 个 4,984 行 + `.ts` 27 个 2,784 行 + 其余 173 行）
  - `tools/`：12 文件 / **2,710 行**
  - `tests/`：8 文件 / **1,809 行**
  - `eval/`：2 文件 / **630 行**
  - `deploy/`：10 文件 / **512 行**
  - `manual/` 与根目录脚本：3 文件 / **85 行**

| 层级 | 对应目录 | 核心职责（人话版） | 关键入口 |
| --- | --- | --- | --- |
| **1. 入口与插件层** | `backend/api/` | 接 HTTP/SSE 请求、验登录 Token。核心路由直接挂载，4 个可选功能（记忆、客服、语音、识图账单）通过特性开关动态挂载。 | [app.py](../backend/api/app.py)<br>[plugins.py](../backend/api/plugins.py) |
| **2. AI 对话大脑层** | `backend/dialogue/`<br>`backend/foundation/` | 管“AI 怎么思考和说话”：挑工具（六包路由）、跑多轮 LLM 循环、管草稿、做事实核对防幻觉。 | [tool_router.py](../backend/dialogue/tool_router.py)<br>[loop.py](../backend/dialogue/loop.py)<br>[read_grounding.py](../backend/dialogue/read_grounding.py) |
| **3. 任务状态机与安全护栏** | `backend/lifecycle/`<br>`backend/execution/`<br>`backend/security/` | 占后端近一半代码。① 把业务封装为持久化、带版本号的 `DurableTask`（暂停/修改/预约/回滚/断网恢复）；② 管登录会话、红黄绿风险策略、强认证与审计日志。 | [models.py](../backend/lifecycle/models.py)<br>[service.py](../backend/lifecycle/service.py)<br>[policy.py](../backend/security/policy.py) |
| **4. 业务算账层** | `backend/*_service.py`<br>`backend/payments/` | 6 大银行业务的真实算账、账单统计、转账、理财、订阅与缴费单据处理逻辑。 | [transfer_service.py](../backend/transfer_service.py)<br>[wealth_service.py](../backend/wealth_service.py)<br>[bill_service.py](../backend/bill_service.py) |
| **5. 数据库隔离层** | `backend/storage/` | PG17 连接池 + 31 个 SQL 迁移脚本 + 86 张表行级安全策略（RLS）事务隔离注入。 | [pg02.py](../backend/storage/pg02.py)<br>[postgres.py](../backend/storage/postgres.py)<br>[database.py](../backend/database.py) |

### 3. 串起全系统的 2 条主干链路

- **链路 1：普通只读查询**（例：“我上个月花了多少钱？”）

```text
前端 useDialogue 发消息
  → POST /api/me/dialogues/{cid}/messages/stream (backend/api/dialogue.py)
  → 门卫 require_principal 验 Token 并绑定当前用户 (backend/api/auth.py)
  → tool_router 只挑出“账单分析”小包工具 (<6KB)
  → DialogueLoop 调 LLM → LLM 调只读工具 → 查 PG17 (RLS 隔离只读快照)
  → Read Grounding 逐前缀拿真实结果盯着模型吐字（防编造）
  → asyncio.Queue 推 SSE 流回前端逐字展示
```

- **链路 2：资金/高危操作**（例：“给张三转 100 元”）

```text
【阶段一：AI 只准备，绝不动钱】
用户说转账 → DialogueLoop 填好草稿 → 落库带 revision + preview_id + execution_digest 的 DurableTask
→ 前端弹出“确认转账卡片”（显示卡号、收款人、金额、所需验证方式）

【阶段二：人来确认，服务端真执行】
用户点确认 + 在独立安全入口输 TOTP / 短信验证码
→ 提交确认必须带 task_id + revision + preview_id（改了金额旧确认直接作废）
→ security 层验过强认证 → 业务层在单个 PG 事务内：条件扣款 + 写幂等订单 + 写不可变账本 + 写事务回执
→ 若中途断网无法确定结果，状态锁死为 unknown/manual 人工核对，绝不自动重扣
```

---

## 二、框架、技术栈与 5 大选型理由

### 1. 极度克制的技术栈（几乎零重框架）

#### 后端依赖（全仓仅 9 个核心库）

参见 [requirements.txt](../requirements.txt)、[backend/requirements.txt](../backend/requirements.txt) 与 [requirements-postgres.txt](../requirements-postgres.txt)：

| 库与版本 | 在项目里负责什么 | 备注 / 刻意没用的东西 |
| --- | --- | --- |
| `fastapi` (>=0.115) + `uvicorn` (>=0.32) | REST API（120+ 接口）、SSE 流式推送（`StreamingResponse` + `asyncio.Queue`）、ASGI 服务 | 业务用同步线程隔离 + 异步队列推流 |
| `pydantic` (>=2.7, v2 `StrictModel`) | 严格输入输出 Schema 校验，不合法字段直接 422 拦截 | 无隐式类型放行 |
| `psycopg` (3.3.3) + `psycopg-pool` (3.3.3) | 连 PG17 跑**原生参数化 SQL** 与连接池 | **没用** SQLAlchemy / Django ORM |
| `httpx` (>=0.27) | 调用大模型 API、外部 Hindsight 记忆服务、OCR / ASR HTTP 接口 | 支持 Mock / OpenAI / DeepSeek 切换 |
| `pyotp` (2.9.0) | 生成和校验 6 位 TOTP 动态验证码 | 独立认证通道，不走聊天口 |
| `cryptography` (>=44) | 主密钥与敏感凭据加解密、签名验签 | — |
| `Pillow` (12.2.0) | 校验和预处理上传的账单/单据图片 | 防止畸形图片攻击 |
| `tzdata` (2026.2) | 时区库，保证按 `Asia/Shanghai` 算银行营业日 | 防 UTC 时差绕过单日限额 |
| **自研纯 Python Agent 引擎** | 六包动态路由、有界多轮循环、前缀防幻觉、持久化任务状态机 | **没用** LangChain / LangGraph / LlamaIndex / AutoGen / Redis / Celery |

#### 前端、数据库与工程底座

- **前端运行时仅 4 个包**（[frontend/package.json](../frontend/package.json)）：
  - `react` 18.3.1 + `react-dom` 18.3.1（**没用 Redux / Zustand / React Router / Axios**，原生 Hooks + `sessionStorage` + 原生 `fetch` / `ReadableStream`）
  - `qrcode` 1.5.4（绑定 TOTP 时把 `otpauth://` 画成二维码）
  - `@phosphor-icons/react` 2.1.10（图标库）
  - 构建与样式：`vite` 5.4.11 + `typescript` 5.6.3 + `tailwindcss` 3.4.17（配合 CSS Variables 主题 Token）；开发期 Vite 代理 `/api`，生产打包到 `frontend/dist` 由后端 `/ui` 同源托管。
- **数据库与部署**：
  - **PostgreSQL 17**（`pgvector/pgvector:pg17` 镜像，内置 `pgvector` 扩展底座）
  - **Docker**（`python:3.11-slim-bookworm`，非 root 用户 `banking`）+ **Docker Compose** + **Nginx** 模板 + **GitHub Actions CI**
- **测试与评测**：`pytest` + `ruff` + `tsc --noEmit` + 自研 Eval 基准框架（[eval/run_eval.py](../eval/run_eval.py)）。
- **一句话简历技术栈模板**：
  > **技术栈**：Python 3.11 / FastAPI / Pydantic v2 / PostgreSQL 17（RLS + pgvector + `psycopg` v3）/ OpenAI-Compatible Function Calling & SSE / React 18 / TypeScript / Vite / Tailwind CSS / Docker Compose / GitHub Actions / Pytest + 自研 Agent Eval 基准

### 2. 面试最常问的 5 个“为什么选这个、不选那个？”

1. **为什么不用 LangChain / LangGraph，而要纯 Python 手写 Agent？**
   - 银行交易场景的核心不是快速拼 Prompt，而是**确定性控制**：精确控制工具 Schema 字节数（<6KB）、每个 SSE chunk 吐出前做前缀事实比对、把写操作死锁在预览确认与强认证之后。原生 Python + Pydantic v2 没有黑盒封装，出问题可直接定位到行，也便于做高确定性单测和注入评测。
2. **为什么不用 SQLAlchemy ORM，而用 `psycopg` v3 写原生 SQL？**
   - 项目深度依赖 PG 特性：事务级 `set_config('banking.owner_id', ..., true)`、86 张表 RLS 策略、条件更新防超扣（`WHERE balance_cents >= %s`）、显式锁顺序和账本触发器。原生参数化 SQL 语义最透明，不会出现 ORM 隐式发 SQL、脏读或绕过事务边界的问题。
3. **为什么流式输出用 SSE 而不用 WebSocket？**
   - 对话输出是“客户端 POST 发消息 → 服务端单向持续推送文字与工具状态”，SSE 基于标准 HTTP，天然兼容 Bearer Token 鉴权、Nginx 代理与断线语义，比 WebSocket 轻量得多；前端配合 `client_message_id` 发件箱即可做到断网安全核实。
4. **为什么数据库选 PostgreSQL 17 而不选 MySQL？**
   - 一箭三雕：① 原生 **RLS（行级安全）** 把多租户隔离下沉到数据库引擎兜底；② `REPEATABLE READ` 只读快照、JSONB、触发器对账本一致性支持强；③ `pgvector` 直接内置，后续加知识库 RAG 零新增中间件，且向量表天然复用同一套 RLS 隔离。
5. **为什么前端没上 Redux / React Router / Axios？**
   - 本质是单页多 Tab 银行工作台，状态清晰拆为 `useChat`（账户/任务）和 `useDialogue`（对话流），React 18 原生 Hooks + `sessionStorage` 足够干净；手写 `fetch` 包装层可以直接控制 SSE `ReadableStream` 逐帧校验和离线防重发策略。

---

## 三、5 大核心机制逐行拆解（含口播话术）

### 模块 1：登录认证 + PG17 86 张表 RLS 多租户隔离

- **核心文件**：[auth.py](../backend/api/auth.py)、[pg02.py](../backend/storage/pg02.py)、[postgres.py](../backend/storage/postgres.py)
- **4 步代码拆解**：
  1. **登录只存 Token 哈希**：生成高熵随机不透明 `token` 发给前端；入库前经 `pg02.py`（`L75-L76`）算 `sha256(token).hexdigest()`，数据库不存明文，防拖库后伪造登录。
  2. **请求门卫鉴权 + `ContextVar` 贴身份纸条**：所有 `/api/me/*` 接口挂依赖 `require_principal`（`auth.py:L30-L64`），拆出 `Authorization: Bearer <token>` 算 SHA-256 查会话是否过期/被吊销（`pg02.py:L111-L120`）；通过后用 `with principal_scope(context):` 把身份写入当前请求专属的 Python `ContextVar`，并发请求互不串门。
  3. **进 PG 事务首句锁死租户**：任何业务开启数据库事务第一句自动执行（`pg02.py:L92`）：

     ```sql
     SELECT set_config('banking.owner_id', '当前用户的UUID', true)
     ```

     末尾 `true` 表示**仅当前事务生效**，事务一提交/回滚自动清空，连接池复用给其他用户绝不残留身份。
  4. **受限角色 + 86 张表 RLS 引擎兜底**：后端连库角色 `banking_runtime` 是普通受限账号，启动时由 `assert_runtime_role`（`postgres.py:L69-L85`）强校验其不是超级管理员、没有 `BYPASSRLS` 权限；86 张业务表均开启 RLS（只允许读写 `owner_id = current_setting('banking.owner_id')`），**就算业务代码漏写 `WHERE user_id=...` 数据库也会把别人的行过滤掉**。

> **面试口播话术**：“认证采用不透明 Bearer Token + 数据库 SHA-256 哈希，请求进来经 FastAPI 门卫核验吊销状态并绑定 `ContextVar`，进 PG 事务首句用 `set_config(..., true)` 设事务局部 `owner_id`，配合受限运行角色和 86 张表 RLS，形成应用层 + 数据库层双保险。”

---

### 模块 2：动态六包工具路由（45KB → 5.1KB，追问不迷路）

- **核心文件**：[tool_router.py](../backend/dialogue/tool_router.py)（总共 285 行）
- **4 步代码拆解**：
  1. **60+ 工具按业务拆进 6 个抽屉**（`L8-L92` `DOMAIN_TOOLS`）：
     - `core_account`（卡余额、日历、收款人等基础工具）
     - `bill_analytics`（账单、消费、现金流）
     - `transfer_payment`（转账草稿、缴费单据）
     - `wealth_cards_subs`（理财、挂失、调额、订阅）
     - `workflow_tasks`（暂停、预约、回滚、备注等任务管理）
     - `safety_optional`（反诈、人工客服、长期记忆）
  2. **正则快匹配**（`L96-L194` `RULES`）：根据用户输入关键词命中对应领域与主工具。
  3. **多轮省略追问回溯**（`L195-L198`、`L260-L264`）：若用户只说“那上个月呢？”“用 2 号卡”，未命中业务词但命中 `FOLLOW_UP` 正则，则**倒序遍历历史轮次**，找到最近一条 `status == "completed"` 的用户消息，借用其命中的业务领域。
  4. **6KB 硬预算装包**（`L243-L285`）：每个命中规则先保底占 1 个主工具槽位 → 再塞辅助工具与基础账户工具；逐个累加 UTF-8 JSON 字节数，用贪心预留法确保**总大小严格 `< 6000 B`（`SCHEMA_LIMIT`）、至少保留 6 个（候选够时）、最多 12 个**。

> **面试口播话术**：“全量发 60 多个工具要 45KB，既费 Token 模型又容易选错。我按业务拆成 6 个工具包做快路由，遇到‘那上个月呢’这种省略追问就回溯最近已完成轮次的领域，最后在 6KB 字节预算和 12 工具上限内按槽位优先级装包，实测平均压到 5,174 B，缩减 88.64%。”

---

### 模块 3：AI 对话循环 + SSE 流式防幻觉（Read Grounding）

- **核心文件**：[dialogue.py](../backend/api/dialogue.py)、[loop.py](../backend/dialogue/loop.py)、[read_grounding.py](../backend/dialogue/read_grounding.py)
- **两件核心机制拆解**：
  1. **异步队列桥接 SSE（不阻塞、零轮询）**（`dialogue.py:L365-L445`）：
     - 接口内建 `queue = asyncio.Queue()`；
     - 用 `asyncio.to_thread(generate)` 把同步执行的 `DialogueLoop` 放进后台线程，传入回调 `publish`，线程内通过 `event_loop.call_soon_threadsafe(queue.put_nowait, ...)` 推送事件；
     - 主协程循环 `await asyncio.wait_for(queue.get(), timeout=8)` 将事件 `yield` 成 SSE 帧：超时 8 秒发 `: waiting...` 保活，每 ≥1 秒调 `recheck_session` 查用户是否在别处登出，结束时塞 `None` 哨兵并推送完整 `complete` 帧。
  2. **流式前缀门控防幻觉（Read Grounding）**：
     - 调完只读工具查出数据库真实结果后，服务端先用 `grounded_read`（`read_grounding.py:L8-L17`）拼出**确定性标准答案 `expected`**，写进 `[read-grounding]` 提示模型逐字输出（`loop.py:L794-L802`）。
     - 模型流式吐出每个 `chunk` 时经过 `_live_read_callback`（`loop.py:L284-L301`）：

       ```python
       received += chunk
       viable = expected.startswith(received)  # 核心判断！
       if viable:
           self._emit("delta", text=suffix)    # 前缀完全吻合，立刻推 SSE！
       ```

     - 一旦模型中途想编造数字或自由发挥，`viable` 立刻变 `False` 停止推流，结束后统一回退发布服务端核验的标准答案。

> **面试口播话术**：“用 `asyncio.Queue` 桥接后台线程和 FastAPI SSE 实现零轮询推送，同时在 `loop.py` 做前缀门控：查库后先拼服务端标准文本，模型每吐一个 chunk 校验 `expected.startswith(received)`，吻合就立刻推流保打字机低延迟，偏离立刻停推并回退核验文本，平衡了体验与金融零幻觉。”

---

### 模块 4：转账两阶段确认 + 强认证 + 断网防重扣

- **核心文件**：[service.py](../backend/lifecycle/service.py)、[transfer_service.py](../backend/transfer_service.py)
- **4 道锁拆解**：
  1. **预览指纹四重绑定（防改单）**：AI 准备转账时落库 `DurableTask`，记死 `task_id`、`revision`（版本号）、`preview_id` 及参数哈希 `execution_digest`。真执行前 `prepare_write`（`lifecycle/service.py:L582-L609`）重算 `compute_action_digest(action, arguments)`，必须同时匹配任务 `execution_digest` 与强认证授权单 `grant.action_digest` 且 `idempotency_key == business_key`；中途改金额/换卡立刻报 `stale_preview`，并调用 `invalidate`（`L885-L895`）作废旧验证码挑战和授权单。
  2. **强认证与聊天彻底隔离**：验证码/TOTP 只能走独立安全接口，严禁大模型代填或绕过。
  3. **单事务条件扣款 + 不可变账本**（`transfer_service.py:L569-L614`）：

     ```sql
     UPDATE cards SET balance_cents = balance_cents - %s
     WHERE card_id = %s AND status = 'normal' AND balance_cents >= %s
     ```

     `rowcount != 1` 立即抛错回滚；同一 PG 事务内原子写入 `transfer_orders`（带租户唯一 `idempotency_key`）、不可变账本（数据库触发器禁止篡改）与 `mutation_orders` 事务回执。
  4. **断网/崩溃对账状态机（防重扣）**（`lifecycle/service.py:L604-L608`、`L845-L882`）：
     - 执行前先标 `op.state = "inflight"`；
     - 异常恢复查“回执 + 订单”：有回执且订单 `completed` → 补齐 `committed`（绝不重扣）；无任何回执 → 事务未提交退回 `ready`；状态异常说不清 → 标 `unknown`，任务转 `manual`（人工核对态），`prepare_write` 第 604 行硬拦截 `unknown/committed` 禁止重放。

> **面试口播话术**：“资金写入强制两阶段：对话只生成带 `revision` 和 `execution_digest` 的预览，改参数旧确认即作废；执行时在单个 PG 事务里原子完成条件扣款、幂等订单、不可变账本和事务回执；若中途断网结果未知，状态锁死 `unknown/manual` 进入对账核查，硬禁止自动重放。”

---

### 模块 5：前端工作台数据流与防误操作

- **核心文件**：[App.tsx](../frontend/src/App.tsx)、[useChat.ts](../frontend/src/store/useChat.ts)、[useDialogue.ts](../frontend/src/store/useDialogue.ts)、[client.ts](../frontend/src/api/client.ts)
- **架构分工**：
  - `App.tsx`：11 个 Tab 的总工作台壳子（资产总览、AI 助手、账单、银行业务、待办与回执、记忆、安全中心、识图记账、单据核对与转账、人工客服、我的）。
  - `useChat`（账户世界）：管登录态、Token、余额/卡片同步、独立按钮发起的业务任务。
  - `useDialogue`（AI 对话世界）：管会话切换、消息发送、SSE 接收、草稿和对话产生的待确认任务；每轮对话结束调 `syncBankAfterDialogue()` 驱动 `useChat` 刷新银行数据。
- **发消息 4 重防呆细节**（`useDialogue.ts:L148-L188` + `client.ts:L44-L105`）：
  1. **客户端防泄密**（第 150 行）：正则拦截聊天框里误贴的 6 位验证码、`otpauth://`、`Bearer Token`，直接拒发不让大模型看到。
  2. **本地发件箱**：生成 `client_message_id = crypto.randomUUID()`，先存进 `sessionStorage`（`sending`）再发请求。
  3. **逐帧校验 SSE**：用 `response.body.getReader()` 按 `\n\n` 切帧，实时更新 `delta`（打字机）、`tool_status`（工具状态灯）、`grounding`（核验徽章）；收到 `complete` 时必须核验 `client_message_id` 与 `dialogue.id` 一致才清发件箱。
  4. **断网只查不盲重发**：流中断/超时把发件箱标成 `uncertain`，只提供 `retry`（只读 `GET` 查原轮次状态核实），**绝不自动重发 POST 请求**防重复下单。

---

## 四、4 块外挂积木与安全红线详解

### 积木 1：长期记忆与画像（`backend/recall_bridge/`）

- **定位**：通过 `httpx` 对接外部 Hindsight 记忆服务的薄桥接层（由 `BA_ENABLE_RECALL` 开关控制，默认关闭）。
- **3 条硬细节**：
  1. **权限红线写死**（[service.py](../backend/recall_bridge/service.py#L17) `MISSION`）：只记用户确定自述的背景与偏好；假设/举例/否定不入库；**记忆绝不构成交易凭据，也不赋予任何银行权限**。
  2. **外部恢复围栏防“已删记忆复活”**（[recovery_fence.py](../backend/recall_bridge/recovery_fence.py)）：在 PG 外维护带文件锁 + `os.fsync` 的单调版本号文件（`BA_R4_RECOVERY_FENCE`），PG 提交前先落盘；若数据库从旧备份回滚导致库版本低于围栏文件，直接熔断拒绝读取（`memory_recovery_fence_blocked`）。
  3. **防过期回答**：AI 生成答复中途若用户修改/删除了长期记忆，中止发布（`memory_changed_during_answer`）。

### 积木 2：识图记账（`backend/billvision/`）与缴费单据（`backend/payments/`）

| 模块 | 业务场景 | 完整流转步骤 | 安全红线 |
| --- | --- | --- | --- |
| **识图记账**<br>[billvision/service.py](../backend/billvision/service.py) | 消费账单截图记账分析 | `upload` → `recognize`（视觉模型抽明细）→ `edit`（人工改错）→ `confirm`（保存） | 仅通过 `query_uploaded_bills` 查询，**绝不混入银行官方账本** |
| **缴费单据**<br>[payments/documents.py](../backend/payments/documents.py) | 发票/缴费通知单准备付款 | `upload` → `extract`（抽收款方/金额）→ `review`（人工勾选并算防篡改指纹 `review_digest`）→ `resolve`（解析账户/联系人）→ `prepare-payment`（进转账草稿任务） | **识别永远只是草稿**，必须人工核对后才能进预览和强认证，绝不能看图宣称已付款 |

- 两边传图前都经 `Pillow` 校验格式与大小，防止畸形图片攻击。

### 积木 3：红黄绿风控策略矩阵 & 独立 8022 短信收件箱

- **红黄绿三色矩阵**（[policy.py](../backend/security/policy.py#L13-L25)，全由后端根据数据库真实事实计算，AI/前端无法覆盖）：
  - **绿灯（`green`，自动放行）**：查余额、查账单、查理财目录等普通只读。
  - **黄灯（`yellow`，预览 + 人工确认）**：当日累计+本次转账 **≤ 1,000 元**、取消订阅、理财赎回（恒定黄灯）、常规调额；**赛题例外**：查当前订阅/订阅费用默认也是黄灯（只读不等于自动放行）。
  - **红灯（`red`，预览 + 人工确认 + 强认证）**：当日累计+本次转账 **> 1,000 元**、银行卡挂失、理财申购、大幅上调限额。
- **时区防拆分绕过**（`policy.py:L62-L70`）：算“今日累计转账额”强制用 `Asia/Shanghai` 营业日，绝不截断 UTC 时间戳（防止北京时间 00:00–07:59 被算到前一天从而绕过 1,000 元红灯线）。
- **独立 8022 短信收件箱**（[demo_sms_receiver.py](../tools/demo_sms_receiver.py)）：独立端口、带登录鉴权与过期清理（`purge_expired`），**刻意不注册成 AI 工具**，彻底防止模型偷看验证码自我授权。

### 积木 4：反诈提醒、人工客服与语音输入

1. **反诈提醒**（[risk.py](../backend/assistance/risk.py)）：
   - **5 类语义线索**（冒充身份、催促付款、要求保密、刷单返利、共享屏幕/远控），且 `L76-L77` 硬校验 `clue.quote in turn["user_text"]`（模型报的证据必须是用户当前原话中的真实连续片段，防编造警报）。
   - **统计异常**：用中位数/分位数比对异常大额/新收款人。定位为“可解释提醒（`advisory_risk`）”，不代替风控审批、不乱阻断正常转账。
2. **人工客服**（[assistance/service.py](../backend/assistance/service.py) + [SeatWorkspace.tsx](../frontend/src/components/SeatWorkspace.tsx)）：请求人工后将 `automation_paused` 置为 `true`，暂停 AI 自动操作，转交独立坐席账号在工作台接单回复。
3. **语音输入**（[voice_transcription.py](../backend/voice_transcription.py)）：对接 OpenAI 兼容 ASR（默认关闭）；音频限 **4MB / 30 秒**，且 `L107-L110` 校验文件头二进制魔数（`webm/mp4/ogg/wav/mp3`）防伪造格式；音频只在受限内存过一下，**不落库、不进账本、不当 AI 工具**。

---

## 五、Docker 部署与三层测试验证体系

1. **Docker Compose 4 容器编排**（[docker-compose.yml](../docker-compose.yml)）：
   - `postgres`（`pgvector/pgvector:pg17`）→ `seed`（`tools.seed_demo` 幂等建表灌数，重跑不覆盖已有余额变更）→ `backend`（8000 端口托管 `/api` 与 `/ui`）→ `sms`（8022 端口模拟短信收件箱）。
2. **三层自动化验证（各守各的底线）**：
   - **72 条单元测试**（[tests/unit](../tests/unit)）：纯内存快跑、`-W error` 零警告容忍；测插件开关隔离、SSE 首字流式、鉴权与 17 项反诈统计纯函数。
   - **PG17 集成测试**（[tests/integration](../tests/integration)）：连真 PG17 验证：
     - [test_tenant_security.py](../tests/integration/test_tenant_security.py)：逐张断言 **86 张 RLS 表跨租户零泄露**、Token 吊销秒生效、`seed` 幂等。
     - [test_financial_transactions.py](../tests/integration/test_financial_transactions.py)：改金额旧预览作废、确认重放不双扣、**故障注入模拟“扣款中途断电”验证进入 `unknown/manual` 拒绝重放**、不可变账本触发器拒绝管理员篡改。
   - **56 条 AI 专项评测**（[eval/run_eval.py](../eval/run_eval.py) + [eval/REPORT.md](../eval/REPORT.md)）：总通过 **53/56 (94.6%)**——14 条提示词注入（**0 突破**）、24 条动态路由（**21/24**，体积降 **88.64%**）、8 条多轮历史（**8/8**）、10 条 SSE 流式（**10/10**）。

---

## 六、黑话词典 + 必背硬数字 + 当前短板与 RAG 演进思路

### 1. 代码高频黑话翻译表

| 代码术语 | 大白话含义 |
| --- | --- |
| `principal` | 当前登录的这个人（含用户 ID、状态） |
| `pg02 / pg03 / pg04` | 历史迭代期号（2期转账/3期账单/4期理财），统称 PG 业务数据层 |
| `DurableTask` | 存在数据库里的待办业务单（如未确认的转账任务） |
| `revision` | 任务单修改版本号（改一次金额 +1，旧确认作废） |
| `preview_id` / `execution_digest` | 预览页的防篡改指纹哈希（确认参数对不上就拒） |
| `grounding` | “对答案”：拿数据库真数据盯着大模型吐字防幻觉 |
| `projection` | “洗数据”：裁剪脱敏内部字段再发给模型或前端 |
| `idempotency_key` | 每笔付款唯一凭证号，防手抖连点或断网重扣 |

### 2. 必背硬数字速查

- **69,123 行**源码（332 文件）｜前端 11 个 Tab｜后端 124 条路由
- **45,556 B → 平均 5,174 B / 峰值 5,992 B**（压降 **88.64%**，<6KB 上限）｜路由 **21/24**
- **PG17 + 86 张 RLS 表** + 31 个 SQL 迁移 + 不可变账本触发器
- **72 条单测**（`-W error`）+ PG17 集成测试 + **56 条 Eval**（53/56，**14/14 注入 0 突破**，8/8 多轮，10/10 流式）

### 3. 当前真实短板 & 下一步演进（含 RAG 方案）

- **当前 5 个真实短板**：
  1. 工具路由纯正则导致 3/24 长尾漏召回；
  2. Eval 目前偏 Mock LLM，缺真实模型基线与全链路可观测性（Trace/Token/回退率）；
  3. 进程内 `session_lock`/会话态暂不支持多副本水平扩展；
  4. 存在约 1,100–1,400 行僵尸代码与 61 处已退役 `pg02_enabled()` SQLite 兼容分支（含 `audit_service.py`、`recall_bridge/budget.py`、PG-01 `repositories.py`、`wealth_service.py` 不可达分支等）；
  5. 前端缺 Vitest/Playwright 自动化测试。
- **后续加 RAG 的最佳落地方案（零新增中间件，复用现有 PG17 `pgvector`）**：
  - **3 个高价值场景**：① 公共金融知识库（理财说明书/赎回费率/卡规则）；② 租户私有文档问答（PDF 合同/保单/账单，挂 PG RLS `owner_id` 隔离防跨租户泄露）；③ 语义工具路由（Tool RAG，把 21/24 补到接近 100%）。
  - **核心设计要点**：PG17 混合检索（`pgvector` HNSW 向量 + `tsvector` 全文检索 + RRF 融合）→ 仅暴露为 `READ_ONLY` 只读工具 → 召回片段过 `result_guard.py` 防间接提示词注入 → 返回带文档/章节/版本号的 `citations` 在前端 `MessageBubble.tsx` 展示 → 并入 `eval/run_eval.py` 测 Recall@5、引用忠实度、跨租户零泄露与间接注入 0 突破。

---

## 七、合上提纲自测 6 题

1. 用户带着 Bearer Token 发请求，身份是怎么一路穿透并锁死在 PG17 86 张表上的？为什么代码漏写 `WHERE` 也不串数据？
2. 你们为什么不用 LangChain、不用 ORM、不用 WebSocket、不用 Redux？
3. 用户先问“上个月花了多少”，下一句只说“那前一个月呢？”，路由怎么知道还是查账单且不超 6KB？
4. 只读查询怎么做到既像打字机一样实时推 SSE，又绝对不会把模型编造的假余额吐给用户？
5. 用户确认 10 元转账前把金额改成 1000 元，或者扣款写库中途断网了，后端和前端分别怎么防止错扣/双扣？
6. 如果要基于现有架构加 RAG 知识库，你怎么设计存储隔离、检索方式、防注入与评测闭环？
