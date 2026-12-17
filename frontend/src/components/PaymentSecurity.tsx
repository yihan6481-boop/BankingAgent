import { RiskReview } from './RiskReview'
import { useEffect, useState } from 'react'
import { request, ApiError } from '../api/client'
import { GesturePad } from './GesturePad'
import { MobileIcon } from './MobileIcon'
import { PreviewIdentity, type RecipientSummary } from './PreviewIdentity'
import { bindingOf } from '../integrationTypes'
import type { Binding, UiState, TaskView } from '../integrationTypes'

export interface PaymentSecurityStatus {
  enabled: boolean
  configured?: boolean
  phone_masked?: string
  notice?: string
  sms_threshold_cents?: number
}

const base = '/me/mobile'

export function PaymentSecurityCenter({ sid, onChanged }: { sid: string; onChanged: () => void }) {
  const [status, setStatus] = useState<PaymentSecurityStatus | null>(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false),
    [open, setOpen] = useState(false)
  const [token, setToken] = useState(''),
    [phone, setPhone] = useState(''),
    [pin, setPin] = useState(''),
    [again, setAgain] = useState(''),
    [gesture, setGesture] = useState(''),
    [gestureAgain, setGestureAgain] = useState('')

  useEffect(() => {
    void request<PaymentSecurityStatus>(base + '/security', sid)
      .then(setStatus)
      .catch(e => setError(e.message))
  }, [sid])

  const submit = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    const values = { bootstrap: token, phone, payment_pin: pin, gesture }
    setToken('')
    setPin('')
    setAgain('')
    setGesture('')
    setGestureAgain('')
    try {
      const r = await request<{ reauthentication_required: boolean }>(base + '/security/configure', sid, 'POST', values)
      if (r.reauthentication_required) {
        setError('安全凭据已重置，旧会话与授权已撤销。请重新登录。')
        onChanged()
      } else {
        setStatus(await request(base + '/security', sid))
        setOpen(false)
        onChanged()
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '设置未完成')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="mobile-page security-center">
      <div className="security-hero">
        <span className="detail-symbol">
          <MobileIcon name="shield" size={30} weight="fill" />
        </span>
        <h1>安心，始于每一步验证</h1>
        <p>登录凭据与资金支付验证分级隔离保护</p>
      </div>
      {error && (
        <p role="alert" className="mobile-error">
          {error}
        </p>
      )}
      <div className="security-card">
        <h2>支付验证状态</h2>
        <dl>
          <dt>支付密码</dt>
          <dd>{status?.configured ? '已设置' : '待设置'}</dd>
          <dt>交易手势</dt>
          <dd>{status?.configured ? '已设置' : '待设置'}</dd>
          <dt>安全通知手机</dt>
          <dd>{status?.phone_masked || '尚未登记'}</dd>
          <dt>短信通道</dt>
          <dd>Mock 演示通道</dd>
        </dl>
        <button className="primary full-width" onClick={() => setOpen(!open)}>
          {status?.configured ? '忘记 / 重置 / 换绑支付验证' : '本人设置支付验证'}
        </button>
      </div>

      {open && (
        <form
          className="security-card space-y-3"
          onSubmit={e => {
            e.preventDefault()
            void submit()
          }}
        >
          <h2>{status?.configured ? '受控重置与换绑' : '首次设置'}</h2>
          <p className="muted-copy">
            使用当前本人会话与测试负责人独立发放的一次性引导凭据。自行填写手机号不能领取凭据。重置会撤销旧会话、验证挑战和授权。
          </p>
          <label>
            一次性引导凭据
            <input
              aria-label="一次性引导凭据"
              type="password"
              autoComplete="off"
              className="field w-full"
              value={token}
              onChange={e => setToken(e.target.value)}
            />
          </label>
          <label>
            演示安全手机号
            <input
              aria-label="演示安全手机号"
              inputMode="tel"
              autoComplete="off"
              className="field w-full"
              value={phone}
              onChange={e => setPhone(e.target.value.replace(/\D/g, '').slice(0, 11))}
            />
          </label>
          <label>
            六位支付密码
            <input
              aria-label="设置支付密码"
              type="password"
              autoComplete="new-password"
              inputMode="numeric"
              maxLength={6}
              className="field w-full"
              value={pin}
              onChange={e => setPin(e.target.value.replace(/\D/g, ''))}
            />
          </label>
          <label>
            确认支付密码
            <input
              aria-label="确认支付密码"
              type="password"
              autoComplete="new-password"
              inputMode="numeric"
              maxLength={6}
              className="field w-full"
              value={again}
              onChange={e => setAgain(e.target.value.replace(/\D/g, ''))}
            />
          </label>
          <p>设置交易手势</p>
          <GesturePad label="设置交易手势" onChange={setGesture} />
          <p>再次绘制手势</p>
          <GesturePad label="确认交易手势" onChange={setGestureAgain} />
          <button
            className="primary full-width"
            disabled={
              busy ||
              token.length < 20 ||
              phone.length !== 11 ||
              !/^\d{6}$/.test(pin) ||
              pin !== again ||
              gesture.length < 4 ||
              gesture !== gestureAgain
            }
          >
            {busy ? '正在保存…' : '确认本人设置'}
          </button>
        </form>
      )}

      <div className="security-card">
        <h2>逐级保护策略</h2>
        <p>普通资金操作：支付密码。</p>
        <p>原策略红色操作：叠加交易手势。</p>
        <p>
          红色操作且本次金额超过{((status?.sms_threshold_cents ?? 300000) / 100).toLocaleString('zh-CN')}
          元，红色挂失 / 限额调整、R5产品或未核验的模拟外部收款：叠加演示短信。
        </p>
        <small>金额分档为本轮新增可配置演示规则，未改变银行卡限额或交易范围。最终步骤以本笔服务端预览为准。</small>
      </div>
      <p className="mobile-footnote">
        支付密码与手势均为知识因素；Mock短信不证明真实手机号持有权。Mock短信仅用于演示。人工服务请从客服入口请求。
      </p>
    </section>
  )
}

interface Stage {
  payment_ok: boolean
  gesture_ok: boolean
  gesture_required: boolean
  sms_required: boolean
  phone_masked: string
  send_status: string | null
  resend_available_at: string | null
  attempts_remaining: number
  expires_at: string
}

export function PaymentActionCard({
  sid,
  state,
  busy,
  onConfirm,
  onCancel,
  onRecipient,
  onResume,
  onSecurity,
  onRefresh,
  onSupport,
  onModify,
  assistanceAvailable,
  capabilitiesChecked = true,
}: {
  sid: string
  state: UiState
  busy: boolean
  onConfirm: (b: Binding, text: string) => Promise<unknown>
  onRecipient?: (value: RecipientSummary) => void
  onCancel: (t: TaskView) => Promise<unknown>
  onResume: (t: TaskView) => Promise<unknown>
  onSecurity: () => void
  onRefresh: () => Promise<unknown>
  onSupport?: () => void
  onModify?: () => void
  assistanceAvailable?: boolean
  capabilitiesChecked?: boolean
}) {
  const [stage, setStage] = useState<Stage | null>(null),
    [value, setValue] = useState(''),
    [gesture, setGesture] = useState(''),
    [phrase, setPhrase] = useState(''),
    [error, setError] = useState(''),
    [working, setWorking] = useState(false),
    [verified, setVerified] = useState(false),
    [now, setNow] = useState(Date.now())
  const [blocked, setBlocked] = useState(false)

  const task = state.task!,
    preview = task.preview!,
    binding = bindingOf(sid, task)!,
    cid = task.challenge?.challenge_id
  const bound = { task_id: binding.taskId, revision: binding.revision, preview_id: binding.previewId },
    path = base + `/challenges/${cid}`

  const load = async () => {
    if (!cid) return
    try {
      setStage(await request<Stage>(path + '/state', sid, 'POST', bound))
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取验证状态失败')
    }
  }

  useEffect(() => {
    setStage(null)
    setError('')
    setBlocked(false)
    const passed = task.challenge?.status === 'verified'
    setVerified(passed)
    if (!passed) void load()
  }, [cid, binding.previewId, binding.revision])

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])

  const execute = async (fn: () => Promise<unknown>) => {
    if (working || busy) return
    setWorking(true)
    setError('')
    try {
      await fn()
    } catch (e) {
      const ended =
        e instanceof ApiError &&
        [
          'challenge_attempts_exhausted',
          'payment_auth_locked',
          'challenge_ended',
          'challenge_expired',
          'stale_preview',
          'device_context_changed',
        ].includes(e.code)
      if (ended) setBlocked(true)
      else await load()
      setError(e instanceof Error ? e.message : '验证未完成')
    } finally {
      setValue('')
      setWorking(false)
    }
  }

  const proof = (kind: 'payment' | 'gesture' | 'otp', secret: string) =>
    execute(async () => {
      const out = await request<{ verified: boolean }>(path + '/proof', sid, 'POST', {
        ...bound,
        stage: kind,
        value: secret,
      })
      setGesture('')
      if (out.verified) {
        setVerified(true)
        await onRefresh()
      } else await load()
    })

  const expired = blocked || Date.parse(preview.expires_at) <= now || (!!stage && Date.parse(stage.expires_at) <= now)
  const frozen = busy || working || expired
  const step = !stage?.payment_ok ? 'payment' : stage.gesture_required && !stage.gesture_ok ? 'gesture' : 'otp'
  const cooldown = stage?.resend_available_at
    ? Math.max(0, Math.ceil((Date.parse(stage.resend_available_at) - now) / 1000))
    : 0
  const isRed = preview.permission_level === 'red'

  return (
    <section className="payment-action-card" aria-label="本次支付验证">
      <div className={`security-tier-banner ${isRed ? 'tier-red' : ''}`}>
        <h3>
          <MobileIcon name={isRed ? 'warning' : 'shield'} size={17} weight="fill" />
          核对本次操作
        </h3>
        <span className="security-level">{isRed ? '加强安全验证' : '标准支付验证'}</span>
      </div>

      <PreviewIdentity onRecipient={onRecipient} sid={sid} taskId={binding.taskId} preview={preview} />

      <dl className="payment-amount">
        <dt>{preview.requested_arguments.daily_limit ? '调整后单日限额' : '操作金额'}</dt>
        <dd>¥ {String(preview.requested_arguments.amount ?? preview.requested_arguments.daily_limit ?? '—')}</dd>
      </dl>
      {preview.requested_arguments.remark && (
        <p className="muted-copy">附言：{String(preview.requested_arguments.remark)}</p>
      )}

      {preview.action === 'transfer_money' && (!capabilitiesChecked || assistanceAvailable === false
        ? <p className="risk-status" role="status">
            {capabilitiesChecked ? '辅助提醒暂不可用。' : '辅助提醒服务状态待核实。'}请自行核实收款信息，再按原流程完成支付验证。
          </p>
        : <RiskReview sid={sid} taskId={binding.taskId} revision={binding.revision} onSupport={onSupport} onModify={onModify} />
      )}

      {error && (
        <p role="alert" className="mobile-error">
          {error}
        </p>
      )}

      {!cid && (
        <div className="space-y-2">
          <p className="muted-copy">请先完成本人支付验证设置，再恢复核对本任务。</p>
          <button className="primary full-width" onClick={onSecurity}>
            前往安全中心设置
          </button>
          <button className="secondary full-width" onClick={() => void onResume(task.task)}>
            恢复本任务
          </button>
        </div>
      )}

      {cid && !verified && !expired && stage && (
        <>
          <div className="verification-steps" aria-label="验证进度">
            <span className={stage.payment_ok ? 'done' : step === 'payment' ? 'active' : ''}>1 支付密码</span>
            {stage.gesture_required && (
              <span className={stage.gesture_ok ? 'done' : step === 'gesture' ? 'active' : ''}>2 交易手势</span>
            )}
            {stage.sms_required && <span className={step === 'otp' ? 'active' : ''}>演示短信</span>}
          </div>

          {step === 'gesture' ? (
            <>
              <p className="muted-copy">绘制本人交易手势以继续验证</p>
              <GesturePad onChange={setGesture} disabled={frozen} />
              <button
                className="primary full-width"
                disabled={frozen || gesture.length < 4}
                onClick={() => void proof('gesture', gesture)}
              >
                验证交易手势
              </button>
            </>
          ) : (
            <>
              {step === 'otp' && (
                <>
                  <p className="muted-copy">验证码发送至安全手机号 {stage.phone_masked} · 演示通道</p>
                  <button
                    className="secondary full-width"
                    disabled={frozen || cooldown > 0}
                    onClick={() =>
                      void execute(async () => {
                        await request(path + '/sms', sid, 'POST', bound)
                        await load()
                      })
                    }
                  >
                    {cooldown > 0
                      ? `${cooldown} 秒后可重发`
                      : stage.send_status === 'sent'
                        ? '重新发送演示短信'
                        : '发送演示短信'}
                  </button>
                  <p className="muted-copy">请在独立演示接收器查看本次验证码，普通应用不会返回验证码。</p>
                </>
              )}
              <label>
                {step === 'payment' ? '六位支付密码' : '六位短信验证码'}
                <input
                  aria-label={step === 'payment' ? '支付密码' : '短信验证码'}
                  className="field w-full"
                  type={step === 'payment' ? 'password' : 'text'}
                  inputMode="numeric"
                  autoComplete={step === 'payment' ? 'off' : 'one-time-code'}
                  maxLength={6}
                  value={value}
                  onChange={e => setValue(e.target.value.replace(/\D/g, ''))}
                  disabled={frozen}
                />
              </label>
              <button
                className="primary full-width"
                disabled={frozen || !/^\d{6}$/.test(value) || (step === 'otp' && stage.send_status !== 'sent')}
                onClick={() => void proof(step, value)}
              >
                {working ? '正在校验…' : step === 'payment' ? '验证支付密码' : '验证短信验证码'}
              </button>
            </>
          )}
          <small className="muted-copy">本挑战最多还可尝试 {stage.attempts_remaining} 次；重发不清除失败记录。</small>
        </>
      )}

      {verified && !expired && (
        <>
          <p className="verification-success" role="status">
            <MobileIcon name="check-circle" size={16} weight="fill" />
            本次验证已通过，尚未扣款；点击下方按钮后正式执行。
          </p>
          {preview.confirmation_phrase && (
            <label>
              输入上方确认短语以完成授权
              <p className="confirmation-phrase">{preview.confirmation_phrase}</p>
              <input
                aria-label="确认短语"
                className="field w-full"
                value={phrase}
                onChange={e => setPhrase(e.target.value)}
                autoComplete="off"
              />
            </label>
          )}
          <button
            className="primary full-width"
            disabled={frozen || (!!preview.confirmation_phrase && phrase !== preview.confirmation_phrase)}
            onClick={() => {
              const text = preview.confirmation_phrase ? phrase : '确认'
              setPhrase('')
              void onConfirm(binding, text)
            }}
          >
            {busy ? '正在提交…' : '确认执行当前操作'}
          </button>
        </>
      )}

      {expired && (
        <div className="secure-error">
          <strong>预览或验证已过期</strong>
          <p>旧验证不可继续使用，请重新读取最新参数并生成新预览。</p>
          <button className="primary full-width" disabled={busy} onClick={() => void onResume(task.task)}>
            重新读取并预览
          </button>
        </div>
      )}

      <div className="secure-confirm-actions pt-1">
        <button className="secondary flex-1" disabled={busy || working} onClick={() => void onResume(task.task)}>
          核实 / 恢复任务
        </button>
        <button className="danger-btn" disabled={busy || working} onClick={() => void onCancel(task.task)}>
          取消任务
        </button>
      </div>
    </section>
  )
}
