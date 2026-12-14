# BankingAgent Design System — MASTER

> **Product**: BankingAgent（个人智能银行 AI 工作台）
> **Visual Direction**: Modern Private Banking × Swiss Minimalism（信赖感、克制、信息层级明确、零浮夸渐变）
> **Modes**: Light Mode (Default) + Dark Mode (`html[data-theme="dark"]`, persisted in `localStorage['banking-agent-theme']`)
> **Iconography**: `@phosphor-icons/react`（本地随 Vite 打包，无外网依赖；禁止用 Emoji 充当结构性图标）

---

## 1. 设计准则（Core UX & Visual Rules）

1. **按下前即见理由（Pre-Click Affordance）**：
   - 严格区分 5 级操作按钮：`Primary`（单屏最多 1 个主色实心 CTA）、`Secondary`（明确描边+浅底常规动作）、`Subtle`（微底色辅助入口，含动词+结果微提示）、`Ghost`（工具栏图标必须附带 `title`/`aria-label` 或可见文字）、`Danger`（挂失/退出/取消任务等破坏性操作显式红色语义）。
   - 不对透明图标按钮套用全局灰边 hover 滤镜，避免误导性可点边界。
2. **金融数字纪律（Financial Data Integrity）**：
   - 所有金额、余额、卡号尾号、收益率、倒计时与时间戳强制启用 `font-variant-numeric: tabular-nums`。
   - 银行卡列表、账单收支与交易确认参数采用左标签右数值对齐，防止数字折行错位。
3. **高安全操作显式分层（Trust & Safety First）**：
   - `permission_level === 'red'`（加强验证）与标准支付验证在卡片顶部以独立安全徽章与色带区隔。
   - 步进式验证（`1 支付密码 → 2 交易手势 → 3 演示短信`）清晰展示当前步、剩余次数与预览倒计时。
4. **克制动效（Motion Dial 3/10）**：
   - 仅保留表达空间层级或异步状态反馈的过渡（Sheet 滑入 `180ms cubic-bezier(0.16, 1, 0.3, 1)`，SSE 状态脉动），完整遵守 `prefers-reduced-motion: reduce`。
5. **双端兼容性不变量**：
   - 保留 `useMobileViewport`（`data-mobile-viewport`, `data-keyboard-open`, `--usable-height`, `--viewport-top`）与 `useReadingChrome`（`data-reading`, `data-composer-pinned`）全部 DOM 契约。
   - `BottomSheet` Portal 到 `document.body`，所有主题变量必须定义在 `:root` 与 `:root[data-theme="dark"]`。

---

## 2. 三层色彩 Token（WCAG AA ≥ 4.5:1 对比度）

| 语义角色 | CSS 变量 | Light Mode | Dark Mode | 用途说明 |
|---|---|---|---|---|
| 画布背景 | `--bg-canvas` | `#F4F6FA` | `#0B1220` | 页面底层背景 |
| 主表面 | `--bg-surface` | `#FFFFFF` | `#121B2D` | 卡片、弹窗、侧边栏、底栏 |
| 次级表面 | `--bg-subtle` | `#EEF2F7` | `#18243A` | 输入框底、分段控件轨道、次级面板 |
| 浮层表面 | `--bg-elevated` | `#FFFFFF` | `#1A2740` | 下拉、气泡、悬浮 Sheet |
| 主文字 | `--ink-primary` | `#0F1E36` | `#F1F5F9` | 标题、金额、正文（>14:1） |
| 次文字 | `--ink-secondary` | `#43546D` | `#CBD5E1` | 表单标签、辅助描述（>7:1） |
| 弱化文字 | `--ink-muted` | `#5C6D85` | `#94A3B8` | 说明注释、时间戳（≥5.1:1） |
| 细边框 | `--border-subtle` | `#E2E8F0` | `#1F2E47` | 卡片描边、分割线 |
| 默认边框 | `--border-default` | `#CBD5E1` | `#2A3B58` | 控件边界、输入框描边 |
| 深海主色 | `--brand-navy` | `#0F294A` | `#0D1B30` | 资产卡、品牌深底 |
| 行动主蓝 | `--brand-primary` | `#145094` | `#2563EB` | 主 CTA、选中态、焦点环 |
| 行动蓝悬停 | `--brand-primary-hover` | `#0E3D74` | `#1D4ED8` | Primary Hover |
| 柔蓝底 | `--brand-soft` | `#EBF3FC` | `#172A4A` | 选中高亮、提示胶囊底 |
| 成功语义 | `--success-ink / --success-bg` | `#0D6B4F / #E7F6F0` | `#6EE7B7 / #0D2E25` | 验证通过、已核验、成功回执 |
| 警示语义 | `--warning-ink / --warning-bg` | `#8C4E08 / #FEF5E6` | `#FCD34D / #2E210C` | 风险提示、待核实、手势/短信警示 |
| 危险语义 | `--danger-ink / --danger-bg` | `#B42318 / #FEF2F2` | `#FCA5A5 / #321417` | 红色高危操作、错误提示、退出/取消 |

---

## 3. 排版与间距规范

- **字体栈**：`'IBM Plex Sans', 'PingFang SC', 'Noto Sans SC', 'Microsoft YaHei', system-ui, -apple-system, sans-serif`（零外网阻塞，中文西文基线对齐）。
- **圆角体系**：`--radius-xs: 6px`、`--radius-sm: 10px`、`--radius-md: 14px`、`--radius-lg: 18px`、`--radius-xl: 22px`、`--radius-pill: 999px`。
- **响应式断点**：
  - 移动端 / 平板（`< 1024px`）：全屏 App Shell + 顶部简洁栏 + 底部 4-Tab 栏（`AI 助手 / 总览 / 账单 / 我的`）+ 顶部任务状态条点击展开 Sheet。
  - 桌面端（`>= 1024px`）：左侧固定导航栏（`236px`）+ 中央流式工作区 + 右侧上下文安全审核栏（`360px–380px`，存在待办预览时自动展示）。
