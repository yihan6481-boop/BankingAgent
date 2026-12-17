import { useCallback, useEffect, useRef, useState } from 'react'
import { useDialogue } from './store/useDialogue'
import { DialogueState } from './components/DialogueState'
import { useChat } from './store/useChat'
import { ChatPanel } from './components/AssistantChatPanel'
import { LoginPanel } from './components/LoginPanel'
import { SecureActionCard } from './components/SecureActionCard'
import { FactorPanel } from './components/FactorPanel'
import { TasksPanel } from './components/TasksPanel'
import { MemoryPanel } from './components/MemoryPanel'
import { KnowledgeBasePanel } from './components/KnowledgeBasePanel'
import { BusinessPanel } from './components/BusinessPanel'
import { BillVisionPanel } from './components/BillVisionPanel'
import { api } from './api'
import { HomeDashboard } from './components/HomeDashboard'
import { BillsHub } from './components/BillsHub'
import { ProfileHub } from './components/AccountProfileHub'
import { CurrentTaskPanel } from './components/CurrentTaskPanel'
import { MobileIcon } from './components/MobileIcon'
import type { MobileIconName } from './components/MobileIcon'
import { buildStatusLayers } from './components/statusModel'
import { factorRecovery } from './components/factorRecovery'
import { FactorBindingGuide } from './components/FactorBindingGuide'
import { PaymentsHub } from './components/payments/PaymentsHub'
import type { SecureTask, TaskView } from './integrationTypes'
import { ApiError, request } from './api/client'
import { PaymentActionCard, PaymentSecurityCenter } from './components/PaymentSecurity'
import type { PaymentSecurityStatus } from './components/PaymentSecurity'
import { SmartTransfer } from './components/SmartTransfer'
import { ProductCatalog } from './components/ProductCatalog'
import { SupportPage } from './components/SupportPage'
import { BrandMark } from './components/BrandMark'
import type { RecipientSummary } from './components/PreviewIdentity'
import { cancellationMessage, CANCEL_UNCONFIRMED } from './components/taskCancellation'
import { FaultNotice } from './components/FaultNotice'
import { useMobileViewport } from './hooks/useMobileViewport'
import { useTheme } from './hooks/useTheme'
import { useMediaQuery } from './hooks/useMediaQuery'

type Tab =
  | 'home'
  | 'chat'
  | 'bills'
  | 'profile'
  | 'business'
  | 'tasks'
  | 'memory'
  | 'kb'
  | 'security'
  | 'billvision'
  | 'payments'
  | 'support'

type CapabilityStatus = {
  paid_model_enabled: boolean
  reason: string
  ocr_enabled: boolean
  ocr_reason: string
  memory_configured: boolean
  voice_available?: boolean
  assistance_available?: boolean
  billvision_available?: boolean
  rag_available?: boolean
}

const serviceReason = (code: string) =>
  ({
    offline_disabled: '离线模式已关闭调用',
    model_disabled: '服务端未启用',
    vision_not_configured: '图像服务未配置',
    paid_budget_exhausted: '本地调用额度已用尽',
    budget_configuration_invalid: '本地预算配置无效',
    budget_configuration_mismatch: '本地预算与账本不匹配',
    budget_ledger_invalid: '本地调用账本不可读',
    provider_authentication_failed: '服务商未接受凭据',
    provider_balance_insufficient: '服务商余额不足，需充值',
    provider_rate_limited: '服务商最近一次限流，请稍后重试',
    provider_network_unavailable: '最近一次连接服务商失败',
  }[code] || '配置待核实')

const TITLES: Record<Tab, string> = {
  home: '资产总览',
  chat: 'AI 助手',
  bills: '账单与收支',
  profile: '我的',
  business: '银行业务',
  tasks: '待办与回执',
  memory: '记忆与偏好',
  kb: '知识库',
  security: '安全中心',
  billvision: '识图记账',
  payments: '单据核对与转账',
  support: '人工客服',
}

export default function App() {
  useMobileViewport()
  const ctrl = useChat()
  return <BankingWorkspace key={ctrl.active?.valid ? ctrl.active.id : 'signed-out'} ctrl={ctrl} />
}

function BankingWorkspace({ ctrl }: { ctrl: ReturnType<typeof useChat> }) {
  const { active, sync: syncBank, invalidateSession } = ctrl
  const { theme, toggleTheme } = useTheme()
  const isDesktop = useMediaQuery('(min-width: 1024px)')

  const syncBankAfterDialogue = useCallback(() => {
    void syncBank(true)
  }, [syncBank])
  const [paidStatus, setPaidStatus] = useState<CapabilityStatus | null>(null)
  const [capabilityState, setCapabilityState] = useState<'loading' | 'ready' | 'unknown'>('loading')
  const [capabilityRetry, setCapabilityRetry] = useState(0)
  const capabilitiesChecked = capabilityState === 'ready'
  const recognitionAvailable = capabilitiesChecked && paidStatus?.ocr_enabled !== false
  const capabilityPendingCopy = capabilityState === 'unknown' ? '服务状态未能核实。' : '正在读取服务状态…'
  const dialogue = useDialogue(active, invalidateSession, syncBankAfterDialogue)

  useEffect(() => {
    if (!active?.valid || dialogue.busy) return
    let live = true
    void request<CapabilityStatus>('/me/mobile/capabilities', active.id)
      .then(value => {
        if (!live) return
        setPaidStatus(value)
        setCapabilityState('ready')
      })
      .catch(error => {
        if (!live) return
        if (error instanceof ApiError && error.status === 401) invalidateSession(active.id)
        setPaidStatus(null)
        setCapabilityState('unknown')
      })
    return () => { live = false }
  }, [active?.id, active?.valid, dialogue.busy, capabilityRetry, invalidateSession])

  const [online, setOnline] = useState(navigator.onLine)
  const [support, setSupport] = useState<{ automation_paused: boolean; state: string } | null>(null)

  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    window.addEventListener('online', update)
    window.addEventListener('offline', update)
    return () => {
      window.removeEventListener('online', update)
      window.removeEventListener('offline', update)
    }
  }, [])

  useEffect(() => {
    if (!active?.valid || !capabilitiesChecked || paidStatus?.assistance_available === false) return
    let live = true
    void request<{ automation_paused: boolean; state: string }>('/me/mobile/support', active.id)
      .then(value => {
        if (live) setSupport(current => current ?? value)
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [active?.id, active?.valid, capabilitiesChecked, paidStatus?.assistance_available])

  const [quick, setQuick] = useState(false)
  const [billBusy, setBillBusy] = useState(false)
  const loading = ctrl.loading || billBusy || dialogue.busy
  const bankTask = active?.state?.task
  const dialogueTask = dialogue.ui?.task
  const bankTaskActive = bankTask && !['completed', 'cancelled', 'failed'].includes(bankTask.task.status)
  const standaloneTask =
    quick ||
    (!!bankTask && (!dialogueTask || (!!bankTaskActive && bankTask.task.task.task_id !== dialogueTask.task.task.task_id)))

  const currentState = standaloneTask ? active?.state ?? null : dialogue.ui
  const currentTask = currentState?.task ?? null
  const factor = active?.state?.factor
  const drafts = quick ? [] : dialogue.conv?.state.items ?? []
  const recovery = factorRecovery({
    factor,
    tasks: ctrl.tasks,
    task: currentTask,
    turns: quick ? [] : dialogue.conv?.turns ?? [],
  })
  const layers = buildStatusLayers({
    turn: quick ? null : dialogue.lastTurn,
    task: currentTask,
    drafts,
    factor,
    results: currentState?.results,
    now: Date.now(),
  })

  const [tab, setTab] = useState<Tab>('chat')
  const [reading, setReading] = useState(false)
  const [history, setHistory] = useState<Tab[]>([])
  const [visited, setVisited] = useState<Tab[]>(['chat'])
  const [domain, setDomain] = useState('bill')
  const [productSection, setProductSection] = useState<'products' | 'compare' | 'holdings'>('products')
  const [productVisit, setProductVisit] = useState(0)
  const [contactVisit, setContactVisit] = useState(0)
  const [transferSection, setTransferSection] = useState<'transfer' | 'contacts'>('transfer')
  const [drawer, setDrawer] = useState(false)
  const [services, setServices] = useState(false)
  const [attachments, setAttachments] = useState(false)
  const [cancelFeedback, setCancelFeedback] = useState<{
    sid: string; cid: string; taskId: string; source: 'inspector' | 'tasks' | 'dialogue'; message: string; goal?: string
  } | null>(null)
  const [cancelLocks, setCancelLocks] = useState<Record<string, number>>({})
  const [checkingCancellation, setCheckingCancellation] = useState(false)
  const cancelRequest = useRef<symbol | null>(null)
  const cancelContext = useRef({ sid: active?.id ?? '', cid: dialogue.cid, quick })
  cancelContext.current = { sid: active?.id ?? '', cid: dialogue.cid, quick }
  useEffect(() => {
    setCancelFeedback(null)
    setRequestedTaskId('')
    return () => { cancelRequest.current = null }
  }, [active?.id, dialogue.cid, quick])
  const [requestedTaskId, setRequestedTaskId] = useState('')
  const [taskOpen, setTaskOpen] = useState(false)
  const [inspectorCollapsed, setInspectorCollapsed] = useState(false)
  const [invoiceDocument, setInvoiceDocument] = useState('')
  const [invoiceVersion, setInvoiceVersion] = useState(0)
  const [loginOpen, setLoginOpen] = useState(false)
  const [paymentSecurity, setPaymentSecurity] = useState<PaymentSecurityStatus>({ enabled: false })

  useEffect(() => {
    let live = true
    setPaymentSecurity({ enabled: false })
    if (active?.valid) {
      void request<PaymentSecurityStatus>(`/me/mobile/security`, active.id)
        .then(v => {
          if (live) setPaymentSecurity(v)
        })
        .catch(() => {})
    }
    return () => {
      live = false
    }
  }, [active?.id, active?.valid])

  // Auto-open inspector on desktop when a new active task arrives
  const hasActiveTask = !!currentTask && !['completed', 'cancelled', 'failed'].includes(currentTask.task.status)
  const mobileTaskReview = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (taskOpen && tab === 'chat' && !isDesktop) {
      mobileTaskReview.current?.scrollIntoView({block: 'start'})
      mobileTaskReview.current?.focus({preventScroll: true})
    }
  }, [taskOpen, tab, isDesktop])
  const activeTaskId = currentTask?.task.task.task_id
  const taskAmount = currentTask?.preview?.requested_arguments.amount
  const [recipient, setRecipient] = useState<RecipientSummary | null>(null)
  const recipientId = currentTask?.preview?.requested_arguments.recipient_id
  const matchedRecipient = recipient && recipient.sid === active?.id && recipient.taskId === activeTaskId
    && recipient.previewId === currentTask?.preview?.preview_id ? recipient.name : null
  useEffect(() => {
    if (activeTaskId) {
      setInspectorCollapsed(false)
      setTaskOpen(false)
    }
  }, [activeTaskId])

  useEffect(() => {
    if (!drawer) return
    const previous = document.activeElement as HTMLElement | null
    const panel = document.querySelector('.mobile-drawer')
    const controls = () =>
      Array.from(panel?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled)') || [])
    controls()[0]?.focus()
    const handle = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setDrawer(false)
        return
      }
      if (e.key !== 'Tab') return
      const items = controls(),
        first = items[0],
        last = items[items.length - 1]
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault()
        last?.focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first?.focus()
      }
    }
    document.addEventListener('keydown', handle)
    return () => {
      document.removeEventListener('keydown', handle)
      previous?.focus()
    }
  }, [drawer])

  useEffect(() => {
    if (!services && !attachments) return
    const previous = document.activeElement as HTMLElement | null
    const panel = document.querySelector('.services-sheet')
    const controls = () =>
      Array.from(panel?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled)') || [])
    controls()[0]?.focus()
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setServices(false)
        setAttachments(false)
        return
      }
      if (event.key === 'Tab') {
        const all = controls(),
          first = all[0],
          last = all[all.length - 1]
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault()
          last?.focus()
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault()
          first?.focus()
        }
      }
    }
    document.addEventListener('keydown', handler)
    return () => {
      document.removeEventListener('keydown', handler)
      previous?.focus()
    }
  }, [services, attachments])

  const [, setHealth] = useState<{ backend_version: string; llm_configured: boolean } | null>(null)
  const [healthStatus, setHealthStatus] = useState<'checking' | 'ready' | 'failed'>('checking')
  const checkHealth = () => {
    setHealthStatus('checking')
    void api
      .health()
      .then(v => {
        setHealth(v)
        setHealthStatus('ready')
      })
      .catch(() => setHealthStatus('failed'))
  }
  useEffect(checkHealth, [])
  useEffect(() => {
    setVisited(v => (v.includes(tab) ? v : [...v, tab]))
  }, [tab])

  const go = (page: Tab) => {
    if (page !== 'chat') setTaskOpen(false)
    setDrawer(false)
    setServices(false)
    setAttachments(false)
    if (page !== tab) {
      if (page === 'tasks') void syncBank(true)
      if (tab === 'chat' && /^[0-9]{6}$|验证码|动态码|密码|otpauth:|Bearer\s/i.test(active?.draft || '')) {
        ctrl.setDraft('')
      }
      setHistory(h => [...h.slice(-19), tab])
      setTab(page)
    }
  }
  const back = () => {
    setTab(history[history.length - 1] || 'chat')
    setHistory(h => h.slice(0, -1))
  }
  const goBusiness = (nextDomain: string) => {
    if (nextDomain === 'wealth') {
      setProductSection('products')
      setProductVisit(v => v + 1)
    }
    if (nextDomain === 'transfer') {
      setTransferSection('transfer')
      setContactVisit(v => v + 1)
    }
    setDomain(nextDomain)
    go('business')
  }
  const openProducts = (section: 'products' | 'compare' | 'holdings') => {
    setProductSection(section)
    setProductVisit(v => v + 1)
    setDomain('wealth')
    go('business')
  }
  const openContacts = () => {
    setTransferSection('contacts')
    setContactVisit(v => v + 1)
    setDomain('transfer')
    go('business')
  }
  const shortcut = (target: string) =>
    target === 'bill' ? go('bills') : target === 'billvision' ? go('payments') : goBusiness(target)

  const goChat = (prompt?: string) => {
    if (loading && prompt) return
    setQuick(false)
    go('chat')
    if (prompt) void dialogue.send(prompt)
  }

  const onBillsRead = async (tool: string, args: Record<string, string>) => {
    if (loading) return
    const out = await ctrl.read(tool, args)
    if (out?.error?.code === 'query_authorization_required') goBusiness('bill')
    else if (out) {
      setQuick(true)
      go('chat')
    }
  }

  const resumeFromRecovery = async (task: TaskView) => {
    if (cancelLocks[task.task.task_id] !== undefined) return
    const out = await ctrl.taskAction(task, 'resume')
    setQuick(true)
    go('chat')
    return out
  }
  const returnToRecoveryTask = () => {
    setQuick(true)
    go('chat')
    void ctrl.sync(true)
  }

  const authScreen = !active?.valid || loginOpen
  const isDetail = tab !== 'chat'
  const accountBusy = ctrl.loading || billBusy || dialogue.localBusy
  const showAccounts = () => {
    setDrawer(false)
    setLoginOpen(true)
  }
  const pendingTaskCount = ctrl.tasks.filter(t => !['completed', 'cancelled', 'failed'].includes(t.status)).length
  const showDesktopInspector = isDesktop && !authScreen && !!active && hasActiveTask && !inspectorCollapsed

  const currentCancelFeedback = cancelFeedback?.sid === active?.id && cancelFeedback?.cid === dialogue.cid ? cancelFeedback : null

  const beginCancellation = (taskId: string, source: NonNullable<typeof cancelFeedback>['source'], goal?: string) => {
    const { sid, cid, quick } = cancelContext.current
    const ownsDialogue = dialogue.captureScope()
    const requestId = Symbol()
    cancelRequest.current = requestId
    setCancelFeedback(null)
    return (message: string) => {
      const current = cancelContext.current
      if (cancelRequest.current === requestId && current.sid === sid && current.cid === cid &&
        current.quick === quick && ownsDialogue()) setCancelFeedback({ sid, cid, taskId, source, message, goal })
    }
  }

  const keepCancellationReadOnly = (taskId: string, revision: number) =>
    setCancelLocks(previous => ({ ...previous, [taskId]: revision }))

  const releaseCancellation = (taskId: string, revision: number) =>
    setCancelLocks(previous => {
      if (previous[taskId] !== revision) return previous
      const next = { ...previous }
      delete next[taskId]
      return next
    })

  const checkCancellation = async (taskId: string, fromShortcut: boolean) => {
    const revision = cancelLocks[taskId]
    if (!active?.valid || revision === undefined || checkingCancellation) return
    const ownsDialogue = dialogue.captureScope()
    setCheckingCancellation(true)
    try {
      const exact = await request<SecureTask>(`/me/tasks/${encodeURIComponent(taskId)}`, active.id)
      if (exact.task.task.task_id !== taskId || exact.task.revision < revision) return
      if (exact.task.status === 'manual' && exact.task.reason?.includes('提交状态未知')) return
      const latest = fromShortcut ? await ctrl.sync() : await dialogue.readTaskState()
      if (!latest) return
      const refreshed = latest.task?.task
      if (refreshed?.task.task_id === taskId && refreshed.revision < exact.task.revision) return
      releaseCancellation(taskId, revision)
      setCancelFeedback(previous => previous?.taskId === taskId ? null : previous)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) invalidateSession(active.id)
      else if (ownsDialogue()) {
        const message = error instanceof ApiError ? error.message : '读取原任务状态未完成，请稍后重试。'
        if (fromShortcut) ctrl.setError(message)
        else dialogue.setError(message)
      }
    } finally {
      setCheckingCancellation(false)
    }
  }

  const cancelTask = async (task: TaskView, fromShortcut = standaloneTask, values?: Record<string, unknown>, source: 'inspector' | 'tasks' = 'inspector') => {
    const taskId = task.task.task_id
    if (cancelLocks[taskId] !== undefined) return
    const report = beginCancellation(taskId, source, task.task.contract.goal)
    keepCancellationReadOnly(taskId, task.revision)
    const result = await (fromShortcut ? ctrl.taskAction(task, 'cancel', values) : dialogue.act(task, 'cancel'))
    const message = cancellationMessage(taskId, result?.task, task)
    if (message !== CANCEL_UNCONFIRMED) {
      if (fromShortcut) dialogue.recordCancellation(taskId, result?.task)
      else if (active) ctrl.recordCancellation(active.id, taskId, result?.task)
      releaseCancellation(taskId, task.revision)
    }
    report(message)
    return result
  }

  const applyDialogueOperation = async (turnId: string, callId: string) => {
    const call = dialogue.conv?.turns.find(turn => turn.id === turnId)?.calls.find(item => item.call_id === callId)
    const target = call?.arguments?.reference
    if (call?.name !== 'task_cancel' || typeof target !== 'string') return dialogue.applyOperation(turnId, callId)
    if (cancelLocks[target] !== undefined) return
    const before = dialogue.ui?.task?.task
    const goal = before?.task.task_id === target ? before.task.contract.goal : undefined
    const report = beginCancellation(target, 'dialogue', goal)
    const revision = typeof call.arguments.revision === 'number' ? call.arguments.revision : 0
    keepCancellationReadOnly(target, revision)
    const result = await dialogue.applyOperation(turnId, callId)
    const completed = result?.turns.find(turn => turn.id === turnId)?.calls.find(item => item.call_id === callId)
    const output = completed?.resolution?.kind === 'explicit_action' && completed.resolution.state === 'completed'
      ? completed.resolution.result?.data?.task : undefined
    const message = cancellationMessage(target, output, before)
    if (message !== CANCEL_UNCONFIRMED) {
      if (active) ctrl.recordCancellation(active.id, target, output)
      releaseCancellation(target, revision)
    }
    report(message)
    return result
  }

  const renderActiveTaskBody = () => {
    if (!active || !hasActiveTask || !currentTask) return null
    const state = currentState
    if (cancelLocks[currentTask.task.task.task_id] !== undefined) return (
      <CurrentTaskPanel state={state} busy={loading || checkingCancellation} onTasks={() => go('tasks')} layers={layers}>
        <p className="task-notice" role="status">{CANCEL_UNCONFIRMED}</p>
        <button className="secondary" disabled={loading || checkingCancellation}
          onClick={() => void checkCancellation(currentTask.task.task.task_id, standaloneTask)}>
          读取原任务状态
        </button>
      </CurrentTaskPanel>
    )
    return (
      <>
        <CurrentTaskPanel state={currentState} busy={loading} onTasks={() => go('tasks')} layers={layers}>
          {!paymentSecurity.enabled && (
            <FactorBindingGuide
              recovery={recovery}
              factor={factor}
              tasks={ctrl.tasks}
              task={currentTask}
              busy={loading}
              onOpenSecurity={() => go('security')}
              onSync={() => (quick ? ctrl.sync() : dialogue.sync().catch(e => dialogue.setError(e.message)))}
              onResumeTask={resumeFromRecovery}
            />
          )}
          {state?.task?.preview ? (
            paymentSecurity.enabled ? (
              <PaymentActionCard
                key={active.id + state.task.preview.preview_id}
                sid={active.id}
                state={state}
                busy={loading}
                onConfirm={standaloneTask ? ctrl.confirm : dialogue.confirm}
                onCancel={cancelTask}
                onRecipient={setRecipient}
                onResume={t => (standaloneTask ? ctrl.taskAction(t, 'resume') : dialogue.act(t, 'resume'))}
                onSecurity={() => go('security')}
                onSupport={!capabilitiesChecked || paidStatus?.assistance_available === false ? undefined : () => go('support')}
                assistanceAvailable={paidStatus?.assistance_available}
                capabilitiesChecked={capabilitiesChecked}
                onModify={() => go('tasks')}
                onRefresh={() => (standaloneTask ? ctrl.sync(true) : dialogue.sync())}
              />
            ) : (
              <SecureActionCard
                key={active.id + state.task.preview.preview_id}
                sid={active.id}
                state={state}
                busy={loading}
                actionError={quick ? ctrl.actionError : dialogue.actionError}
                onConfirm={standaloneTask ? ctrl.confirm : dialogue.confirm}
                onVerify={standaloneTask ? ctrl.verify : dialogue.verify}
                onCancel={cancelTask}
                onRecipient={setRecipient}
                onResume={t => (standaloneTask ? ctrl.taskAction(t, 'resume') : dialogue.act(t, 'resume'))}
                onSecurity={() => go('security')}
              />
            )
          ) : quick && state?.task && ['waiting', 'paused', 'active'].includes(state.task.task.status) ? (
            <button disabled={loading} className="primary full-width" onClick={() => void ctrl.taskAction(state.task!.task, 'resume')}>
              恢复并重新预览
            </button>
          ) : null}
        </CurrentTaskPanel>
        <div className="task-state-actions" aria-label="当前任务状态操作">
          <button
            className="secondary"
            disabled={loading}
            onClick={() => {
              if (standaloneTask) void ctrl.sync()
              else void dialogue.sync().catch(e => dialogue.setError(e.message))
            }}
          >
            <MobileIcon name="refresh" size={15} />
            核实最新状态
          </button>
        </div>
      </>
    )
  }

  const pageTitle =
    tab === 'business'
      ? domain === 'transfer'
        ? '智能转账'
        : domain === 'wealth'
          ? '理财产品'
          : domain === 'subscription'
            ? '订阅与代扣'
            : domain === 'card'
              ? '银行卡管理'
              : domain === 'workflow'
                ? '组合办理'
                : TITLES[tab]
      : TITLES[tab]

  return (
    <div className="mobile-stage">
      <main className="mobile-shell" data-reading={tab === 'chat' && !authScreen && reading}>
        {!online && <FaultNotice kind="offline" />}
        {active?.valid && paidStatus && !paidStatus.paid_model_enabled && (
          <FaultNotice kind="model" onSupport={() => go('support')} detail={serviceReason(paidStatus.reason)} />
        )}

        <div className="app-body-grid">
          {!authScreen && active && (
            <aside className="desktop-sidebar" aria-label="主导航栏">
              <div className="sidebar-brand">
                <BrandMark size={34} />
                <div className="sidebar-brand-copy">
                  <strong>BankingAgent</strong>
                  <span>个人智能银行工作台</span>
                </div>
              </div>

              <div className="sidebar-sections" tabIndex={0} role="group" aria-label="工作台和银行业务">
              <nav className="sidebar-group" aria-label="核心工作区">
                <div className="sidebar-group-label">工作台</div>
                {(
                  [
                    ['chat', 'spark', 'AI 助手'],
                    ['home', 'home', '资产总览'],
                    ['bills', 'chart', '账单分析'],
                    ['profile', 'user', '我的账户'],
                  ] as [Tab, MobileIconName, string][]
                ).map(([key, icon, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={`sidebar-nav-item ${tab === key ? 'selected' : ''}`}
                    aria-current={tab === key ? 'page' : undefined}
                    onClick={() => go(key)}
                  >
                    <MobileIcon name={icon} size={18} weight={tab === key ? 'fill' : 'regular'} />
                    <span>{label}</span>
                  </button>
                ))}
              </nav>

              <nav className="sidebar-group" aria-label="高频银行业务">
                <div className="sidebar-group-label">业务与安全</div>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'business' && domain === 'transfer' ? 'selected' : ''}`}
                  onClick={() => goBusiness('transfer')}
                >
                  <MobileIcon name="transfer" size={18} />
                  <span>智能转账</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'payments' || tab === 'billvision' ? 'selected' : ''}`}
                  onClick={() => go('payments')}
                >
                  <MobileIcon name="camera" size={18} />
                  <span>{paidStatus?.ocr_enabled === false ? '单据核对' : '单据识图'}</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'business' && domain === 'wealth' ? 'selected' : ''}`}
                  onClick={() => openProducts('products')}
                >
                  <MobileIcon name="wallet" size={18} />
                  <span>理财产品</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'tasks' ? 'selected' : ''}`}
                  onClick={() => go('tasks')}
                >
                  <MobileIcon name="tasks" size={18} />
                  <span>待办与回执</span>
                  {pendingTaskCount > 0 && <span className="sidebar-nav-badge">{pendingTaskCount}</span>}
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'security' ? 'selected' : ''}`}
                  onClick={() => go('security')}
                >
                  <MobileIcon name="shield" size={18} />
                  <span>安全中心</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'memory' ? 'selected' : ''}`}
                  onClick={() => go('memory')}
                >
                  <MobileIcon name="memory" size={18} />
                  <span>记忆与偏好</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'kb' ? 'selected' : ''}`}
                  aria-current={tab === 'kb' ? 'page' : undefined}
                  onClick={() => go('kb')}
                >
                  <MobileIcon name="book" size={18} weight={tab === 'kb' ? 'fill' : 'regular'} />
                  <span>知识库</span>
                </button>
                <button
                  type="button"
                  className={`sidebar-nav-item ${tab === 'support' ? 'selected' : ''}`}
                  onClick={() => go('support')}
                >
                  <MobileIcon name="headset" size={18} />
                  <span>人工客服</span>
                </button>
              </nav>
              </div>

              <div className="sidebar-footer">
                {hasActiveTask && inspectorCollapsed && (
                  <button
                    type="button"
                    className="subtle-btn"
                    onClick={() => setInspectorCollapsed(false)}
                  >
                    <MobileIcon name="shield" size={16} />
                    <span>展开待确认任务</span>
                  </button>
                )}
                <button
                  type="button"
                  className="sidebar-nav-item"
                  onClick={() => setDrawer(true)}
                >
                  <MobileIcon name="menu" size={18} />
                  <span>历史对话记录</span>
                </button>
                <button
                  type="button"
                  className="sidebar-nav-item"
                  onClick={toggleTheme}
                  aria-label={theme === 'dark' ? '切换为浅色模式' : '切换为深色模式'}
                >
                  <MobileIcon name={theme === 'dark' ? 'sun' : 'moon'} size={18} />
                  <span>{theme === 'dark' ? '切换浅色模式' : '切换深色模式'}</span>
                </button>
                <button
                  type="button"
                  className="sidebar-account-btn"
                  disabled={accountBusy}
                  onClick={showAccounts}
                >
                  <span className="sidebar-account-avatar">{active.principal.display_name.slice(0, 1)}</span>
                  <span className="sidebar-account-meta">
                    <strong>{active.principal.display_name}</strong>
                    <small>点击切换或管理会话</small>
                  </span>
                  <MobileIcon name="chevron" size={14} />
                </button>
              </div>
            </aside>
          )}

          <div className="app-center-column">
            {isDetail && !authScreen && (
              <header className="mobile-app-header">
                <div className="mobile-header-start">
                  <button type="button" className="mobile-icon-button" onClick={back} aria-label="返回上一页" title="返回">
                    <MobileIcon name="back" size={20} />
                  </button>
                  <div className="mobile-brand-text">
                    <strong>{pageTitle}</strong>
                  </div>
                </div>
                <div className="mobile-header-actions">
                  {isDesktop && hasActiveTask && inspectorCollapsed && (
                    <button
                      type="button"
                      className="subtle-btn"
                      onClick={() => setInspectorCollapsed(false)}
                    >
                      <MobileIcon name="shield" size={15} />
                      <span>待确认任务</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="mobile-icon-button"
                    onClick={toggleTheme}
                    aria-label={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                    title={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                  >
                    <MobileIcon name={theme === 'dark' ? 'sun' : 'moon'} size={19} />
                  </button>
                  <button
                    type="button"
                    className="account-badge account-trigger"
                    disabled={accountBusy}
                    onClick={showAccounts}
                    aria-label="切换账户"
                  >
                    {active?.principal.display_name}
                  </button>
                </div>
              </header>
            )}

            {dialogue.error && (
              <div className="mobile-error" role="alert">
                <span>{dialogue.error}</span>
                <button onClick={() => dialogue.setError('')}>收起</button>
              </div>
            )}
            {ctrl.error && ['network_error', 'commit_unknown', 'commit_outcome_unknown'].includes(ctrl.actionError?.code || '') ? (
              <FaultNotice
                kind="unknown"
                detail={ctrl.error}
                onRetry={() => void ctrl.sync()}
                onTasks={() => go('tasks')}
                onSupport={() => go('support')}
              />
            ) : (
              ctrl.error && (
                <div className="mobile-error" role="alert">
                  <span>{ctrl.error}</span>
                  <button onClick={() => ctrl.setError('')}>收起</button>
                </div>
              )
            )}

            {currentCancelFeedback && currentCancelFeedback.source !== 'tasks' && tab !== 'tasks' && (
              <div className="task-notice task-cancellation-notice" role="status">
                <span>{currentCancelFeedback.goal || `原任务（编号尾号 ${currentCancelFeedback.taskId.slice(-6)}）`}。{currentCancelFeedback.message}</span>
                <button className="secondary" onClick={() => {
                  setRequestedTaskId(currentCancelFeedback.taskId)
                  go('tasks')
                }}>查看原任务与回执</button>
                <button className="text-button" aria-label="收起取消结果" onClick={() => setCancelFeedback(null)}>收起</button>
              </div>
            )}

            {active?.valid && capabilityState === 'unknown' && (
              <div className="task-notice task-cancellation-notice" role="status">
                <span>暂时无法核实可选服务的状态。你仍可手工办理、查看历史和完成安全验证。</span>
                <button className="secondary" onClick={() => {
                  setCapabilityState('loading')
                  setCapabilityRetry(value => value + 1)
                }}>重试读取服务状态</button>
              </div>
            )}

            {drawer && (
              <div className="drawer-shade" onClick={() => setDrawer(false)}>
                <aside aria-label="会话管理" className="mobile-drawer" onClick={e => e.stopPropagation()}>
                  <div className="drawer-top">
                    <strong>历史对话</strong>
                    <button className="mobile-icon-button" aria-label="关闭会话管理" onClick={() => setDrawer(false)}>
                      ×
                    </button>
                  </div>
                  <p className="muted-copy">对话记录与登录会话分开管理。历史金融数据需要重新查询，退出会撤销当前凭据。</p>
                  {active?.valid && (
                    <>
                      <button
                        className="mobile-primary full-width"
                        disabled={loading}
                        onClick={() => {
                          setDrawer(false)
                          setQuick(false)
                          setTab('chat')
                          ctrl.clearReadError()
                          void dialogue.make().catch(e => dialogue.setError(e.message))
                        }}
                      >
                        <MobileIcon name="plus" size={16} />
                        开启新对话
                      </button>
                      <h3 className="drawer-section-label">我的对话记录</h3>
                      {dialogue.choices.map(c => (
                        <button
                          key={c.id}
                          disabled={dialogue.localBusy}
                          className={`session-button ${dialogue.cid === c.id ? 'selected' : ''}`}
                          onClick={() => {
                            ctrl.clearReadError()
                            setQuick(false)
                            dialogue.select(c.id)
                            setDrawer(false)
                            setTab('chat')
                          }}
                        >
                          <strong>对话 · {new Date(c.created_at).toLocaleString('zh-CN')}</strong>
                          <small>打开后读取该对话的近期记录</small>
                        </button>
                      ))}
                    </>
                  )}
                  <h3 className="drawer-section-label">外观与账户</h3>
                  <button className="mobile-secondary full-width" onClick={toggleTheme}>
                    <MobileIcon name={theme === 'dark' ? 'sun' : 'moon'} size={16} />
                    {theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                  </button>
                  <button className="mobile-secondary full-width" disabled={accountBusy} onClick={showAccounts}>
                    切换或登录账户
                  </button>
                  {active?.valid && (
                    <button
                      className="danger-btn full-width"
                      disabled={loading}
                      onClick={async () => {
                        await ctrl.logout()
                        setDrawer(false)
                        setTab('chat')
                      }}
                    >
                      退出当前会话
                    </button>
                  )}
                  <button className="mobile-secondary full-width" onClick={() => setDrawer(false)}>
                    关闭
                  </button>
                </aside>
              </div>
            )}

            {authScreen ? (
              <div className="mobile-screen mobile-auth">
                <div className="auth-theme-bar">
                  <button
                    type="button"
                    className="secondary"
                    onClick={toggleTheme}
                    aria-label={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                  >
                    <MobileIcon name={theme === 'dark' ? 'sun' : 'moon'} size={16} />
                    <span>{theme === 'dark' ? '浅色模式' : '深色模式'}</span>
                  </button>
                </div>
                <div className="auth-layout-grid">
                  <div className="auth-hero">
                    <BrandMark size={52} />
                    <span className="auth-hero-badge">
                      <MobileIcon name="shield" size={14} weight="fill" />
                      对话式个人银行演示台
                    </span>
                    <h1>欢迎使用银行智能助手</h1>
                    <p>以自然对话完成账户查询、账单分析与多级核验支付，所有高风险资金操作均需本人预览确认。</p>
                    <ul className="auth-trust-list">
                      <li>
                        <MobileIcon name="check-circle" size={16} weight="fill" />
                        <span>租户隔离会话凭据，随时可切换或撤销</span>
                      </li>
                      <li>
                        <MobileIcon name="check-circle" size={16} weight="fill" />
                        <span>服务端版本化交易预览，防重放防错付</span>
                      </li>
                      <li>
                        <MobileIcon name="check-circle" size={16} weight="fill" />
                        <span>支持深浅主题与全终端响应式审核</span>
                      </li>
                    </ul>
                  </div>
                  <LoginPanel
                    busy={accountBusy}
                    sessions={ctrl.sessions}
                    active={active}
                    onLogin={ctrl.login}
                    onSwitch={ctrl.selectSession}
                    onClose={active?.valid ? () => setLoginOpen(false) : undefined}
                  />
                </div>
              </div>
            ) : active ? (
              <>
                {healthStatus === 'failed' && (
                  <FaultNotice
                    kind="service"
                    onRetry={checkHealth}
                    onTasks={() => go('tasks')}
                    onSupport={() => go('support')}
                  />
                )}
                {support?.automation_paused && tab !== 'support' && (
                  <div className="support-paused-strip">
                    <span>{support.state === 'ended' ? '人工服务已结束，AI 等待你恢复' : '人工服务处理中，AI 已暂停新办理'}</span>
                    <button onClick={() => go('support')}>查看人工服务</button>
                  </div>
                )}

                <div className={`mobile-screen ${tab === 'chat' ? 'mobile-chat-screen' : ''}`}>
                  {(visited.includes('home') || tab === 'home') && (
                    <div hidden={tab !== 'home'} className="retained-page">
                      <HomeDashboard
                        key={active.id}
                        sid={active.id}
                        name={active.principal.display_name}
                        disabled={false}
                        tasks={ctrl.tasks}
                        onTasks={() => go('tasks')}
                        onShortcut={value =>
                          value === 'billvision' ? go('billvision') : value === 'payments' ? go('payments') : goBusiness(value)
                        }
                        onBills={() => go('bills')}
                        onChat={goChat}
                      />
                    </div>
                  )}

                  {(visited.includes('bills') || tab === 'bills') && (
                    <div hidden={tab !== 'bills'} className="retained-page">
                      <BillsHub
                        key={active.id}
                        sid={active.id}
                        busy={loading}
                        onBusiness={() => goBusiness('bill')}
                        onShowResult={onBillsRead}
                        onChat={goChat}
                        onPayments={() => go('payments')}
                      />
                    </div>
                  )}

                  {tab === 'profile' && (
                    <ProfileHub
                      key={active.id}
                      sid={active.id}
                      name={active.principal.display_name}
                      sessionCount={ctrl.sessions.length}
                      taskCount={ctrl.tasks.length}
                      busy={loading}
                      onOpen={p =>
                        p === 'sessions'
                          ? setDrawer(true)
                          : p === 'business'
                            ? goBusiness('card')
                            : p === 'payments'
                              ? go('payments')
                              : go(p)
                      }
                      onSupport={() => go('support')}
                      onLogout={() => {
                        void ctrl.logout()
                        setTab('chat')
                      }}
                    />
                  )}

                  {(visited.includes('chat') || tab === 'chat') && (
                    <div hidden={tab !== 'chat'} className="retained-chat">
                      <div className="assistant-workspace">
                        <ChatPanel
                          key={active.id + ':' + dialogue.cid}
                          sid={active.id}
                          serverVoiceAvailable={paidStatus?.voice_available}
                          recognitionAvailable={recognitionAvailable}
                          capabilitiesChecked={capabilitiesChecked}
                          voiceScope={dialogue.cid + ':' + quick}
                          onReadingChange={setReading}
                          onHistory={() => setDrawer(true)}
                          onProfile={() => go('profile')}
                          onAccount={showAccounts}
                          onThemeToggle={toggleTheme}
                          theme={theme}
                          accountBusy={accountBusy}
                          active={tab === 'chat'}
                          paused={!!support?.automation_paused}
                          onSupport={() => go('support')}
                          name={active.principal.display_name}
                          onShortcut={shortcut}
                          onServices={() => setServices(true)}
                          onAttach={() => setAttachments(true)}
                          draft={quick ? active.draft || '' : dialogue.draft}
                          setDraft={quick ? ctrl.setDraft : dialogue.setDraft}
                          messages={quick ? active.messages : dialogue.messages}
                          loading={loading}
                          sendBlocked={!quick && dialogue.awaitingRecovery}
                          onSend={(text, accepted) => {
                            setQuick(false)
                            return dialogue.send(text, accepted)
                          }}
                          mode={ctrl.mode}
                          setMode={ctrl.setMode}
                          automatic
                          top={
                            !isDesktop && hasActiveTask ? (
                              <section className="chat-task-top">
                                <button
                                  className="active-task-strip"
                                  aria-expanded={taskOpen}
                                  aria-controls="mobile-task-review"
                                  onClick={() => setTaskOpen(!taskOpen)}
                                >
                                  <MobileIcon name="shield" size={18} weight="fill" />
                                  <span>
                                    {recipientId != null && taskOpen
                                      ? matchedRecipient || '收款人编号 ' + String(recipientId)
                                      : (currentTask?.preview ? '待确认操作' : '进行中任务') + ' · ' + (currentTask?.task.task.contract.goal || '查看进度与核对')}
                                  </span>
                                  {taskAmount != null && <strong className="active-task-amount">¥{String(taskAmount)}</strong>}
                                  <MobileIcon name="chevron" size={16} />
                                </button>
                              </section>
                            ) : isDesktop && hasActiveTask && inspectorCollapsed ? (
                              <section className="chat-task-top">
                                <button className="active-task-strip" onClick={() => setInspectorCollapsed(false)}>
                                  <MobileIcon name="shield" size={18} weight="fill" />
                                  <span>
                                    待核对任务已收起：{currentTask?.task.task.contract.goal}（点击在右侧栏展开核对）
                                  </span>
                                  <MobileIcon name="chevron" size={16} />
                                </button>
                              </section>
                            ) : undefined
                          }
                          taskReview={!isDesktop && hasActiveTask && (
                            <div id="mobile-task-review" ref={mobileTaskReview} className="chat-task-content"
                              aria-label="交易核对内容" tabIndex={-1} hidden={!taskOpen}>
                              {taskOpen && renderActiveTaskBody()}
                            </div>
                          )}
                          history={
                            quick
                              ? undefined
                              : {
                                  hasMore: dialogue.history.hasMore,
                                  total: dialogue.history.total,
                                  modelWindow: dialogue.history.modelWindow,
                                  loading: dialogue.historyBusy,
                                  onLoadEarlier: () => void dialogue.loadEarlier(),
                                }
                          }
                        >
                          {!quick &&
                            dialogue.conv &&
                            (dialogue.conv.state.items.length > 0 ||
                              dialogue.conv.turns.some(t =>
                                t.calls.some(c =>
                                  ['explicit_action_required', 'query_authorization_required'].includes(c.result?.code),
                                ),
                              )) && (
                              <details className="dialogue-details">
                                <summary>查看本轮草稿与待核对参数</summary>
                                <DialogueState
                                  dialogue={dialogue.conv}
                                  busy={loading}
                                  onResume={t => dialogue.act(t, 'resume')}
                                  onAuthorize={dialogue.authorize}
                                  onApplyOperation={applyDialogueOperation}
                                  cancelLocks={cancelLocks}
                                  onCheckCancellation={taskId => checkCancellation(taskId, false)}
                                  checkingCancellation={checkingCancellation}
                                />
                              </details>
                            )}
                          {(quick || dialogue.lastTurn || currentTask) && (
                            <details className="conversation-result-tools">
                              <summary>状态核验工具（仅读取结果，不重复发起交易）</summary>
                              {currentTask && ['completed', 'cancelled', 'failed'].includes(currentTask.task.status) && (
                                <CurrentTaskPanel state={currentState} busy={loading} onTasks={() => go('tasks')} layers={layers}>
                                  {!paymentSecurity.enabled && (
                                    <FactorBindingGuide
                                      recovery={recovery}
                                      factor={factor}
                                      tasks={ctrl.tasks}
                                      task={currentTask}
                                      busy={loading}
                                      onOpenSecurity={() => go('security')}
                                      onSync={() =>
                                        quick ? ctrl.sync() : dialogue.sync().catch(e => dialogue.setError(e.message))
                                      }
                                      onResumeTask={resumeFromRecovery}
                                    />
                                  )}
                                </CurrentTaskPanel>
                              )}
                              <p>若回复中断或结果未刷新，可点击下方按钮只读查询最新状态，不会重新发送业务请求。</p>
                              <button
                                className="secondary"
                                disabled={quick ? ctrl.loading : dialogue.localBusy}
                                onClick={() => {
                                  if (quick) void ctrl.sync()
                                  else void dialogue.sync().catch(e => dialogue.setError(e.message))
                                }}
                              >
                                读取最新任务状态
                              </button>
                              <button
                                className="secondary"
                                disabled={quick ? ctrl.loading : dialogue.localBusy}
                                onClick={() => {
                                  if (quick) void ctrl.sync()
                                  else void dialogue.retry(dialogue.lastTurn?.id, dialogue.lastTurn?.client_message_id)
                                }}
                              >
                                {quick ? '核实当前任务' : '核实上一轮答复'}
                              </button>
                            </details>
                          )}
                          {quick && (
                            <button className="mobile-sync" onClick={() => setQuick(false)}>
                              返回 AI 对话流
                            </button>
                          )}
                          {!paymentSecurity.enabled && !currentTask && recovery.needed && (
                            <FactorBindingGuide
                              recovery={recovery}
                              factor={factor}
                              tasks={ctrl.tasks}
                              task={currentTask}
                              busy={loading}
                              onOpenSecurity={() => go('security')}
                              onSync={() => ctrl.sync()}
                              onResumeTask={resumeFromRecovery}
                            />
                          )}
                        </ChatPanel>
                      </div>
                    </div>
                  )}

                  {(visited.includes('business') || tab === 'business') && (
                    <div hidden={tab !== 'business'} className="retained-page">
                      {domain === 'transfer' ? (
                        <SmartTransfer
                          sid={active.id}
                          initialSection={transferSection}
                          navigationVersion={contactVisit}
                          ctrl={ctrl}
                          onPrepared={() => {
                            setQuick(true)
                            setTaskOpen(true)
                            setInspectorCollapsed(false)
                            go('chat')
                          }}
                          onScan={() => go('payments')}
                        />
                      ) : domain === 'wealth' ? (
                        <ProductCatalog
                          sid={active.id}
                          initialSection={productSection}
                          navigationVersion={productVisit}
                          ctrl={ctrl}
                          onPrepared={() => {
                            setQuick(true)
                            setTaskOpen(true)
                            setInspectorCollapsed(false)
                            go('chat')
                          }}
                        />
                      ) : (
                        <fieldset disabled={loading}>
                          <BusinessPanel
                            key={active.id}
                            sid={active.id}
                            initialDomain={domain}
                            ctrl={ctrl}
                            onChat={() => {
                              setQuick(true)
                              go('chat')
                            }}
                            onPrepared={() => {
                              setQuick(true)
                              go('chat')
                              setTaskOpen(true)
                              setInspectorCollapsed(false)
                            }}
                          />
                        </fieldset>
                      )}
                    </div>
                  )}

                  {(visited.includes('billvision') || tab === 'billvision') && (
                    <div hidden={tab !== 'billvision'} className="retained-page">
                      {!capabilitiesChecked || paidStatus?.billvision_available === false ? (
                        <section className="mobile-page">
                          <p className="task-notice" role="status">{capabilitiesChecked ? '图片记账暂不可用。' : capabilityPendingCopy}你可以查看账单记录，或在单据核对中补充可编辑字段。</p>
                          <button className="secondary" onClick={() => go('bills')}>查看账单</button>
                          <button className="secondary" onClick={() => go('payments')}>前往单据核对</button>
                        </section>
                      ) : <BillVisionPanel
                        recognitionAvailable={paidStatus?.ocr_enabled}
                        key={active.id + ':' + invoiceVersion}
                        initialDocumentId={invoiceDocument || undefined}
                        sid={active.id}
                        onBusy={setBillBusy}
                        onExpired={() => {
                          void ctrl.sync()
                        }}
                        onChanged={() => ctrl.invalidateUploaded(active.id)}
                      />}
                    </div>
                  )}

                  {(visited.includes('payments') || tab === 'payments') && (
                    <div hidden={tab !== 'payments'} className="retained-page">
                      <PaymentsHub
                        key={active.id}
                        recognitionAvailable={recognitionAvailable}
                        recognitionStatusKnown={capabilitiesChecked}
                        onManualTransfer={() => goBusiness('transfer')}
                        onInvoice={!capabilitiesChecked || paidStatus?.billvision_available === false ? undefined : id => {
                          setInvoiceDocument(id)
                          setInvoiceVersion(v => v + 1)
                          go('billvision')
                        }}
                        sid={active.id}
                        userId={active.principal.user_id}
                        busy={loading}
                        onOpenTasks={() => go('tasks')}
                        onChat={prompt => {
                          setQuick(false)
                          go('chat')
                          if (prompt) void dialogue.send(prompt)
                        }}
                        onPrepared={() => {
                          setQuick(true)
                          setTab('chat')
                          setTaskOpen(true)
                          setInspectorCollapsed(false)
                          ctrl.setMode('action')
                          void ctrl.sync(true)
                        }}
                      />
                    </div>
                  )}

                  {(visited.includes('tasks') || tab === 'tasks') && (
                    <div hidden={tab !== 'tasks'} className="retained-page">
                      <TasksPanel
                        key={active.id}
                        sid={active.id}
                        tasks={ctrl.tasks}
                        cancelFeedback={currentCancelFeedback}
                        requestedTaskId={requestedTaskId}
                        onOpenRequestedTask={() => setRequestedTaskId('')}
                        cancelLocks={cancelLocks}
                        onCheckCancellation={taskId => checkCancellation(taskId, true)}
                        checkingCancellation={checkingCancellation}
                        busy={loading}
                        onAction={async (t, a, v) => {
                          const out = a === 'cancel' ? await cancelTask(t, true, v, 'tasks') : await ctrl.taskAction(t, a, v)
                          if (out && ['resume', 'return'].includes(a)) {
                            setQuick(true)
                            ctrl.setMode('action')
                            setInspectorCollapsed(false)
                            go('chat')
                          }
                          return out
                        }}
                        run={ctrl.run}
                        onSync={ctrl.sync}
                      />
                      {dialogue.conv && dialogue.conv.state.items.some(x => ['transfer', 'query', 'result'].includes(x.kind)) && (
                        <details className="mobile-page current-conversation-drafts">
                          <summary>当前对话的草稿与记录</summary>
                          <p className="muted-copy">仅来自当前对话；已关联草稿是任务来源，不是另一笔付款。</p>
                          <DialogueState
                            dialogue={dialogue.conv}
                            includeTasks={false}
                            busy={loading}
                            onResume={t => dialogue.act(t, 'resume')}
                            onAuthorize={dialogue.authorize}
                            onApplyOperation={applyDialogueOperation}
                            cancelLocks={cancelLocks}
                            onCheckCancellation={taskId => checkCancellation(taskId, false)}
                            checkingCancellation={checkingCancellation}
                          />
                        </details>
                      )}
                    </div>
                  )}

                  {tab === 'memory' && (paidStatus?.memory_configured === false
                    ? <p className="task-notice" role="status">记忆与偏好暂不可用。你仍可使用历史对话查阅原记录。</p>
                    : capabilitiesChecked ? <MemoryPanel key={active.id} sid={active.id} /> : <p className="task-notice" role="status">{capabilityPendingCopy}</p>)}
                  {(visited.includes('kb') || tab === 'kb') && (
                    <div hidden={tab !== 'kb'} className="retained-page">
                      {!capabilitiesChecked ? <p className="task-notice" role="status">{capabilityPendingCopy}</p>
                        : paidStatus?.rag_available === false ? <section className="mobile-page">
                          <p className="task-notice" role="status">知识库暂不可用。你可以通过银行业务入口办理，或查看原任务及回执。</p>
                          <button className="secondary" onClick={() => go('payments')}>前往银行业务</button>
                          <button className="secondary" onClick={() => go('tasks')}>查看任务与回执</button>
                        </section> : <KnowledgeBasePanel key={active.id} sid={active.id} />}
                    </div>
                  )}
                  {tab === 'security' &&
                    (paymentSecurity.enabled ? (
                      <PaymentSecurityCenter
                        sid={active.id}
                        onChanged={() => {
                          void ctrl.sync(true)
                        }}
                      />
                    ) : (
                      <FactorPanel
                        key={active.id}
                        sid={active.id}
                        factor={factor}
                        busy={loading}
                        run={ctrl.run}
                        actionError={ctrl.actionError}
                        recoveryTask={recovery.needed ? { goal: recovery.goal, taskId: recovery.taskId } : null}
                        onReturnToTask={returnToRecoveryTask}
                        onRefreshFactor={() => ctrl.sync(true)}
                      />
                    ))}

                  {(visited.includes('support') || tab === 'support') && (
                    <div hidden={tab !== 'support'} className="retained-support">
                      {!capabilitiesChecked ? <p className="task-notice" role="status">{capabilityPendingCopy}</p>
                        : paidStatus?.assistance_available === false ? <section className="mobile-page">
                          <p className="task-notice" role="status">在线人工协助暂不可用。涉及资金操作，请查看原任务与回执，必要时通过银行官方渠道核实。</p>
                          <button className="secondary" onClick={() => go('tasks')}>查看任务与回执</button>
                        </section> : <SupportPage
                        key={active.id}
                        active={tab === 'support'}
                        sid={active.id}
                        onTasks={() => go('tasks')}
                        onStatus={setSupport}
                        onResume={() => {
                          setSupport(null)
                          goChat()
                        }}
                      />}
                    </div>
                  )}
                </div>

                {/* Mobile 4-Tab Bottom Navigation */}
                <div className="nav-collapse-slot">
                  <div className="chat-chrome-inner">
                    <nav className="mobile-bottom-nav" aria-label="主导航">
                      {(
                        [
                          ['chat', 'spark', 'AI 助手'],
                          ['home', 'home', '总览'],
                          ['bills', 'chart', '账单'],
                          ['profile', 'user', '我的'],
                        ] as [Tab, MobileIconName, string][]
                      ).map(([key, icon, label]) => (
                        <button
                          key={key}
                          type="button"
                          className={tab === key ? 'selected' : ''}
                          aria-current={tab === key ? 'page' : undefined}
                          onClick={() => go(key)}
                        >
                          <span className="mobile-nav-icon">
                            <MobileIcon name={icon} size={20} weight={tab === key ? 'fill' : 'regular'} />
                          </span>
                          <span>{label}</span>
                        </button>
                      ))}
                    </nav>
                  </div>
                </div>
              </>
            ) : null}
          </div>

          {/* Desktop Right Contextual Security & Task Inspector */}
          {showDesktopInspector && (
            <aside className="desktop-inspector" aria-label="交易核对与安全验证栏">
              <div className="inspector-header">
                <div className="inspector-header-title">
                  <MobileIcon name="shield" size={18} weight="fill" />
                  <span>交易核对与安全验证</span>
                </div>
                <button
                  type="button"
                  className="mobile-icon-button"
                  aria-label="收起右侧核对栏"
                  title="收起核对栏"
                  onClick={() => setInspectorCollapsed(true)}
                >
                  ×
                </button>
              </div>
              <div className="inspector-body" tabIndex={0} aria-label="核对栏内容">{renderActiveTaskBody()}</div>
            </aside>
          )}
        </div>

        {services && (
          <div className="service-shade" onClick={() => setServices(false)}>
            <section
              className="services-sheet"
              role="dialog"
              aria-modal="true"
              aria-label="全部服务抽屉"
              onClick={e => e.stopPropagation()}
            >
              <div className="sheet-grip" />
              <div className="sheet-heading">
                <h2>全部服务</h2>
                <button className="plain-icon" aria-label="关闭全部服务" onClick={() => setServices(false)}>
                  ×
                </button>
              </div>
              {(
                [
                  [
                    '账户与交易',
                    [
                      ['wallet', '查余额', '银行卡余额合计', () => go('profile')],
                      ['cards', '银行卡管理', '限额与挂失', () => goBusiness('card')],
                      ['receipt', '查账单', '账单与收支', () => go('bills')],
                      ['transfer', '智能转账', '核对收款对象后办理', () => goBusiness('transfer')],
                      ['camera', paidStatus?.ocr_enabled === false ? '单据核对' : '识图办理', '缴费、记账与对账', () => go('payments')],
                      ['user', '收款联系人', '管理既有收款档案', openContacts],
                    ],
                  ],
                  [
                    '理财与订阅',
                    [
                      ['wallet', '选理财', '四类模拟产品', () => openProducts('products')],
                      ['cards', '产品对比', '选择两至三款', () => openProducts('compare')],
                      ['chart', '持仓与合同', '本金、份额与合同', () => openProducts('holdings')],
                      ['receipt', '订阅与代扣', '先授权查询，再核对取消', () => goBusiness('subscription')],
                    ],
                  ],
                  [
                    '办理与帮助',
                    [
                      ['tasks', '我的待办', '任务与核验回执', () => go('tasks')],
                      ['transfer', '组合办理', '保留条件与步骤依赖', () => goBusiness('workflow')],
                      ['book', '知识库', '查看银行条款和个人资料', () => go('kb')],
                      ['memory', '记忆与偏好', '管理保存与使用范围', () => go('memory')],
                      ['shield', '安全中心', '支付密码与手势设置', () => go('security')],
                      ['headset', '客服与反馈', '查看真实接入状态', () => go('support')],
                    ],
                  ],
                ] as [string, [MobileIconName, string, string, () => void][]][]
              ).map(([title, items]) => (
                <div className="service-group" key={title}>
                  <h3>{title}</h3>
                  <div>
                    {items.map(([icon, label, desc, action]) => (
                      <button key={label} onClick={action}>
                        <span className="service-icon">
                          <MobileIcon name={icon} size={20} />
                        </span>
                        <span className="service-group-copy">
                          <strong>{label}</strong>
                          <small>{desc}</small>
                        </span>
                        <MobileIcon name="chevron" size={16} />
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </section>
          </div>
        )}

        {attachments && (
          <div className="service-shade" onClick={() => setAttachments(false)}>
            <section
              className="services-sheet attachment-sheet"
              role="dialog"
              aria-modal="true"
              aria-label="添加附件"
              onClick={e => e.stopPropagation()}
            >
              <div className="sheet-grip" />
              <div className="sheet-heading">
                <h2>添加图片或单据</h2>
                <button className="plain-icon" aria-label="关闭添加附件" onClick={() => setAttachments(false)}>
                  ×
                </button>
              </div>
              <button className="attachment-option" onClick={() => go('payments')}>
                <MobileIcon name="camera" size={26} />
                <strong>{paidStatus?.ocr_enabled === false ? '核对缴费单与凭证' : '识别缴费单与凭证'}</strong>
                <small>核对后准备转账，已付款不重复扣款</small>
              </button>
              <button
                className="attachment-option"
                onClick={() => {
                  setInvoiceDocument('')
                  setInvoiceVersion(v => v + 1)
                  go(paidStatus?.billvision_available === false ? 'bills' : 'billvision')
                }}
              >
                <MobileIcon name="receipt" size={26} />
                <strong>{paidStatus?.billvision_available === false || paidStatus?.ocr_enabled === false ? '查看已保存的消费账单' : '识别消费账单'}</strong>
                <small>{paidStatus?.billvision_available === false || paidStatus?.ocr_enabled === false ? '图片识别暂不可用' : '支持 JPEG / PNG 图片；导入记账不发起付款'}</small>
              </button>
            </section>
          </div>
        )}
      </main>
    </div>
  )
}
