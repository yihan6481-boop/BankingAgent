# BankingAgent 交接文档（完整数据恢复 + RAG V2 + DeepSeek 联调）

> **整理日期**：2026-12-16 ｜ **适用对象**：后续开发/维护接手人、答辩演示、测试验收
> **本次联调时的仓库状态**：RAG V2、完整演示库 `banking_agent_full`、前端引用卡片与知识库工作台、评测套件均已落地并完成联调验证。当前版本的验收结果见 [README](../README.md)。

---

## 一、接手速览：先看这 5 件事

1. **核心服务启动**：
   ```powershell
   .\run_integrated.ps1
   ```
   启动后访问 **http://127.0.0.1:8000/ui/**（当前本地服务已按验证规范停止，需要时运行上述脚本即可拉起）。
2. **当前连接的数据库**：本机 PostgreSQL 17（`127.0.0.1:5432`）上的 **`banking_agent_full`**（Schema 版本 `33`），认证凭据通过外部 passfile `%USERPROFILE%/.banking-agent/pg17/pgpass.conf` 注入。
   - **重要**：本机原有的旧库 `banking_demo`（停留在 v17 迁移历史）**完整保留未动**；另有前期过渡库 `banking_agent_demo`（v32）。日常开发与演示请继续使用 `banking_agent_full`。
3. **大模型与向量配置**：
   - 对话模型：**DeepSeek API**（`LLM_PROVIDER=openai`、`OPENAI_BASE_URL=https://api.deepseek.com`、`OPENAI_MODEL=deepseek-chat`、`LLM_THINKING=enabled`），密钥保存在 gitignored 的 `.env` 中（`OPENAI_API_KEY`）。
   - 向量模型：本地轻量 ONNX 模型 **`bge-small-zh-v1.5`**（模型目录 `%USERPROFILE%\.banking-agent\models\bge-small-zh-v1.5`，`EMBEDDING_PROVIDER=onnx`，零 PyTorch/LangChain 依赖）。
   - 精排与改写：`RAG_RERANKER=ollama`（`RAG_RERANK_MODEL=qwen3.5:9b`，超时/不可用自动降级为 `heuristic`）、`RAG_REWRITE_PROVIDER=heuristic`、`RAG_MIN_VECTOR_COSINE=0.58`。
4. **可登录的演示账号（密码统一为 `Demo#2026`）**：

   | 用户名 | 姓名 | 风险等级 | 交易流水数 | 预置私有文档（RLS 隔离） |
   | --- | --- | --- | ---: | --- |
   | `demo1` | 林悦 | R2 | 226 | 《深圳宝安西乡房屋租赁补充协议》 |
   | `demo2` | 陈静 | R3 | 206 | — |
   | `demo3` | 周浩 | R3 | 180 | 《家庭房贷车贷备忘及家庭账户专用合同》 |
   | `demo4` | 刘建国 | R4 | 172 | — |
   | `demo5` | 王磊 | R2 | 214 | — |
   | `demo_alice` | Alice | R2 | 3 | 《Demo Alice 专属私人财富顾问补充协议》 |
   | `demo_bob` | Bob | R2 | 3 | 《Demo Bob 个人分期付款与隐私备忘协议》 |
   | `demo_charlie` | Charlie | R2 | 3 | — |

5. **安全铁律未动**：AI 仅负责只读查询与草稿/预览准备，任何资金或高危操作仍严格绑定 `revision + preview_id + execution_digest` 与独立强认证界面；所有新增私有知识库表均纳入 PostgreSQL 17 RLS 行级隔离（当前共 **88 张 RLS 表**）。

---

## 二、数据库与迁移结构

### 1. 新增 SQL 迁移

- [0032_knowledge_base.sql](../backend/storage/sql/0032_knowledge_base.sql)：
  - 创建 `kb` Schema 及公共只读表 `kb.documents`、`kb.chunks`（含 `lex_tsv` + GIN 索引、`embedding DOUBLE PRECISION[]`、`embedding_model`）。
  - `banking_runtime` 仅拥有 `SELECT` 权限，无写入权限；不启用 RLS，不破坏原有租户表策略。
- [0033_kb_v2_parent_child_and_user_rls.sql](../backend/storage/sql/0033_kb_v2_parent_child_and_user_rls.sql)：
  - 为 `kb.chunks` 增加父子切片字段：`parent_id`、`parent_content`、`char_start`、`char_end`。
  - 新增租户私有知识库表 `kb.user_documents` 与 `kb.user_chunks`（`ON DELETE CASCADE`），两张表均开启 `ENABLE/FORCE ROW LEVEL SECURITY`，策略为 `owner_uuid = core.require_owner()`（`banking_runtime` 可读写删本人数据，`banking_migrator` 保留迁移权限）。

### 2. 数据库现状（`banking_agent_full`）

- **迁移版本**：`33`
- **交易流水**：`1,007` 条（覆盖深圳 5 人物及 Alice/Bob/Charlie）
- **理财产品**：`6` 款（`1` 招商招钱宝货币A、`2` 天弘余额宝货币、`3` 招银理财招睿日开一个月滚动持有、`4` 招银理财招睿泓瑞全明星债基90天持有、`5` 招银理财招睿量化稳健一年持有日开1号固收增强、`901` Demo Savings Portfolio）
- **公共知识库**：`21` 篇文档、`62` 个切片（`62` 条已向量化）
- **私有知识库**：`4` 篇文档、`8` 个切片（`8` 条已向量化）

### 3. 数据初始化与同步脚本

- [tools/provision_full_db.py](../tools/provision_full_db.py)：幂等创建并初始化 `banking_agent_full`（执行 `0001..0033` 迁移、导入 `final_pg_demo` 与 `seed_demo` 数据、补充 `demo1..demo5` 支付安全凭据与联系人）。
- [tools/seed_kb.py](../tools/seed_kb.py)：修改 [backend/rag/corpus/](../backend/rag/corpus/01_transfer_and_limits.md) 后，执行以下命令即可幂等同步公共知识库与向量：
  ```powershell
  python -m tools.seed_kb --database banking_agent_full
  ```

---

## 三、RAG V2 架构与核心文件索引

### 1. 检索与入库流水线

```text
用户提问（如“招银理财一个月滚动持有到期忘了点赎回会怎样？”）
  → [tool_router.py] 动态路由在 <6KB 预算内带入 kb_search
  → [rewriter.py] 多轮指代补全与金融同义词改写
  → [service.py] PG17 双路混合检索：
       ① 词法路：中文二字切片 + 金融术语词表 → to_tsquery('simple', ...) + ts_rank_cd
       ② 向量路：bge-small-zh-v1.5 余弦相似度（公共 kb.chunks + 当前租户 RLS kb.user_chunks）
       ③ RRF 融合（k=60）
  → [reranker.py] 精排（heuristic / Ollama qwen3.5:9b，失败自动降级）
  → [service.py] 间接提示词注入清洗 + 父子上下文组装（parent_content）
  → [answer_contract.py & prose.py] 标明 [公共知识库]/[个人私有文档] 引用出处并输出
```

### 2. 后端文件清单

| 模块 | 职责 |
| --- | --- |
| [backend/rag/corpus/](../backend/rag/corpus/01_transfer_and_limits.md) | 21 篇结构化中文银行 Markdown 文档（含 5 款理财说明书、账户一二三类户、跨行时效与费率、跨境与线上支付、退款与预授权、反诈案例、业务边界清单） |
| [backend/rag/corpus.py](../backend/rag/corpus.py) | 父子切片器（按 `##` 聚合父段落，子切片带重叠窗口与字符偏移） |
| [backend/rag/tokenizer.py](../backend/rag/tokenizer.py) | 中英文混合分词、银行复合术语保留、脱敏占位符剥离 |
| [backend/rag/embeddings.py](../backend/rag/embeddings.py) | 解耦向量客户端（支持本地 ONNX `bge-small-zh-v1.5`、Ollama、OpenAI 兼容接口及无向量降级） |
| [backend/rag/rewriter.py](../backend/rag/rewriter.py) | 多轮追问指代改写与同义词扩展（`heuristic` / `ollama` / `openai`） |
| [backend/rag/reranker.py](../backend/rag/reranker.py) | 精排器（`heuristic` 多信号精排 / Ollama `qwen3.5:9b` / `openai`，带超时降级） |
| [backend/rag/private_kb.py](../backend/rag/private_kb.py) | 私有文档解析（`.md` / `.txt` / `.pdf` via `pypdf`）、租户入库、详情读取与级联删除 |
| [backend/rag/service.py](../backend/rag/service.py) | 公共 + 私有双层混合检索、RRF 融合、注入清洗、PG17 同步 |
| [backend/rag/routes.py](../backend/rag/routes.py) | 鉴权 API：`GET /api/me/kb/documents`、`GET /api/me/kb/documents/{doc_id}`、`POST /api/me/kb/user-documents`、`DELETE /api/me/kb/user-documents/{doc_id}`、`POST /api/me/kb/search` |
| [backend/rag/dialogue.py](../backend/rag/dialogue.py) | 对话工具 `kb_search` 适配与最近对话历史透传 |

### 3. 对话主链路与安全边界联动

- [backend/api/plugins.py](../backend/api/plugins.py)：通过 `BA_ENABLE_RAG=1` 注册 `rag.routes`。
- [backend/dialogue/tools.py](../backend/dialogue/tools.py)：注册 `kb_search` 为只读工具，并在 `_execute` 使用动态 `descriptions()` 校验。
- [backend/dialogue/tool_router.py](../backend/dialogue/tool_router.py)：扩展规则与产品/合同关键词路由至 `kb_search`（总 Schema 仍严格 `< 6,000 B`）。
- [backend/dialogue/loop.py](../backend/dialogue/loop.py)：`kb_search` 走 `dialogue-facts-1` 自然综合通道（不走逐字前缀 `grounded_read`），并在 `_stage_tool_calls` 中允许 `kb_search` 检索词经脱敏清洗后继续执行而不触发 `invalid_json_arguments`。
- [backend/dialogue/answer_contract.py](../backend/dialogue/answer_contract.py) & [backend/dialogue/prose.py](../backend/dialogue/prose.py)：格式化 `[公共知识库]` / `[个人私有文档]` 证据片段，允许正常自我介绍并认可 `kind=kb_reference` 证据。
- [backend/dialogue/projection.py](../backend/dialogue/projection.py)：白名单放行知识库引用与检索元数据字段。

### 4. 前端改动清单（已构建至 `frontend/dist/`）

- [frontend/src/api/kb.ts](../frontend/src/api/kb.ts)：KB API 客户端（列表、详情、上传、删除、调试检索）。
- [frontend/src/components/KBCitations.tsx](../frontend/src/components/KBCitations.tsx) & [MessageBubble.tsx](../frontend/src/components/MessageBubble.tsx)：对话气泡下方渲染可展开的知识库引用卡片（公共/私有徽标、文档版本章节、检索模式、改写词、得分与原文摘录）。
- [frontend/src/components/KnowledgeBasePanel.tsx](../frontend/src/components/KnowledgeBasePanel.tsx) & [App.tsx](../frontend/src/App.tsx)：新增独立 **“知识库”** Tab，支持公共目录浏览、私有 `.md/.txt/.pdf` 上传与删除、以及在线检索调试。
- [frontend/src/store/useChat.ts](../frontend/src/store/useChat.ts)、[useDialogue.ts](../frontend/src/store/useDialogue.ts)、[MobileIcon.tsx](../frontend/src/components/MobileIcon.tsx)、[chat.css](../frontend/src/styles/chat.css)：引用数据结构提取与样式支持。

---

## 四、测试与评测验收记录

| 检查项 | 命令 | 结果 | 备注 / 范围说明 |
| --- | --- | --- | --- |
| 代码格式与 Lint | `python -m ruff format --check backend tools tests eval` & `python -m ruff check backend tools tests eval` | **通过**（209 文件） | 最后一次编辑后执行 |
| 单元测试 | `python -m pytest tests/unit -v -W error` | **96/96 通过** | 最后一次编辑后执行，含 [test_rag_kb.py](../tests/unit/test_rag_kb.py) 与 [test_rag_v2_regressions.py](../tests/unit/test_rag_v2_regressions.py) |
| 主基准评测（Mock） | `python eval/run_eval.py --mode mock --dataset eval/dataset.jsonl --output eval/REPORT.md` | **53/56 通过** | 最后一次编辑后执行；注入突破 **0/14**，路由 21/24 且全部 `< 6,000 B`，多轮 8/8，流式 10/10 |
| 前端类型检查与产物 | `cd frontend && npx tsc --noEmit && npm run build` | **通过** | `tsc --noEmit` 通过，`frontend/dist/` 已更新 |
| PG17 集成测试 | `python -m pytest tests/integration -v` | **13/13 通过** | 覆盖 **88 张 RLS 表**与 `test_private_kb_rls_isolation_and_cascade_delete`（运行于最后一次 `tool_router.py` 1 行正则补充之前） |
| RAG V2 消融评测 | `python eval/run_rag_eval.py --output eval/RAG_REPORT.md` | **通过** | 30 条用例：`hybrid_rerank` Recall@3=**1.0000** / Recall@5=**1.0000** / MRR=**0.9583**；拒答 **3/3**；间接注入拦截 **3/3**（运行于最后一次 `tool_router.py` 正则补充之前） |
| 在线 DeepSeek + PG17 Hybrid 实测 | `http://127.0.0.1:8000`（`demo3`、`demo1`） | **通过** | 验证 `demo3` SQL+RAG 联动、私有房贷合同问答、`demo1` 跨租户 0 泄露及多卡余额查询 |

---

## 五、日常运维与交接注意事项

1. **Ollama 进程说明**：当前配置 `RAG_RERANKER=ollama`（`qwen3.5:9b`）。若本机未启动 Ollama，`reranker.py` 会自动安全降级为 `heuristic` 精排，不会影响服务可用性；如需完整体验大模型精排，确保 `ollama serve` 在本机 `11434` 端口运行即可。
2. **依赖与安全边界**：
   - 新增唯一轻量后端依赖为 `pypdf>=5,<6`（已写入 [backend/requirements.txt](../backend/requirements.txt)）。
   - `.env`、`local-security` 密钥目录及 `~/.banking-agent/models/bge-small-zh-v1.5` 均在 Git 忽略/工程外目录，切勿将 `.env` 或密钥提交到版本库。
3. **后续建议动作**：
   - 确认改动无误后，建议按模块分批做一次 `git commit`（注意检查不要把临时日志或个人密钥带入）；
   - 如需在 Docker Compose 中默认开启完整混合向量检索，需在镜像/容器环境挂载或配置 `EMBEDDING_PROVIDER` 与对应模型目录/端点。
