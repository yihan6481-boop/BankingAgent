import { useRef, useState } from 'react'
import type { Session } from '../store/useChat'
import { MobileIcon } from './MobileIcon'

const demoAccounts = ['demo_alice', 'demo_bob', 'demo_charlie'] as const

export function LoginPanel({
  busy,
  sessions,
  active,
  onLogin,
  onSwitch,
  onClose,
}: {
  busy: boolean
  sessions: Session[]
  active: Session | null
  onLogin: (username: string, password: string) => Promise<unknown>
  onSwitch: (sid: string) => Promise<unknown>
  onClose?: () => void
}) {
  const [account, setAccount] = useState<string | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [pending, setPending] = useState<string | null>(null)
  const passwordField = useRef<HTMLInputElement>(null)
  const disabled = busy || pending !== null
  const available = sessions.filter(session => session.valid && Date.parse(session.expiresAt) > Date.now())
  const customSessions = available.filter(session => !demoAccounts.some(demo => demo === session.username))

  const switchAccount = async (session: Session) => {
    setPending(session.id)
    try {
      if (await onSwitch(session.id)) onClose?.()
    } finally {
      setPending(null)
    }
  }

  return (
    <section className="account-panel" aria-labelledby="account-panel-title">
      <div className="account-panel-heading">
        <h2 id="account-panel-title">{active?.valid ? '切换或登录账户' : '选择演示账户或登录'}</h2>
        {active?.valid && <span className="account-badge">当前 · {active.principal.display_name}</span>}
      </div>

      <div className="demo-accounts" aria-label="演示账户">
        {demoAccounts.map(demo => {
          const session = available.find(item => item.username === demo)
          const current = session && session.id === active?.id
          return (
            <button
              type="button"
              key={demo}
              className="account-option"
              aria-pressed={account === demo || !!current}
              disabled={disabled || !!current}
              onClick={() => {
                if (session) {
                  void switchAccount(session)
                  return
                }
                setAccount(demo)
                setPassword('')
                passwordField.current?.focus()
              }}
            >
              <strong>{demo}</strong>
              <small>
                {current
                  ? '当前登录中'
                  : session && pending === session.id
                    ? '正在切换…'
                    : session
                      ? '已登录 · 点击一键切换'
                      : '点击后输入密码'}
              </small>
            </button>
          )
        })}
      </div>

      {!!customSessions.length && (
        <ul className="saved-accounts" aria-label="已登录账户">
          {customSessions.map(session => (
            <li key={session.id}>
              <button
                type="button"
                className="account-option"
                disabled={disabled || session.id === active?.id}
                onClick={() => void switchAccount(session)}
              >
                <strong>{session.principal.display_name}</strong>
                <small>
                  {session.id === active?.id
                    ? '当前账户'
                    : pending === session.id
                      ? '正在切换…'
                      : '已登录 · 一键切换'}
                </small>
              </button>
            </li>
          ))}
        </ul>
      )}

      <form
        className="account-form"
        aria-busy={pending === 'login'}
        onSubmit={async e => {
          e.preventDefault()
          const login = account || username.trim()
          if (disabled || !login || !password) return
          setPending('login')
          try {
            if (await onLogin(login, password)) onClose?.()
          } finally {
            setPassword('')
            setPending(null)
          }
        }}
      >
        {account ? (
          <div className="account-form-heading">
            <span>
              准备登录：<strong>{account}</strong>
            </span>
            <button
              type="button"
              className="text-button"
              disabled={disabled}
              onClick={() => {
                setAccount(null)
                setPassword('')
              }}
            >
              改用其他账号
            </button>
          </div>
        ) : (
          <label>
            用户名
            <input
              className="field w-full"
              name="username"
              value={username}
              disabled={disabled}
              placeholder="如 demo_alice"
              onChange={e => setUsername(e.target.value)}
              autoComplete="username"
              required
            />
          </label>
        )}

        <label>
          登录密码
          <div className="password-field-wrap">
            <input
              ref={passwordField}
              className="field w-full"
              type={showPassword ? 'text' : 'password'}
              value={password}
              disabled={disabled}
              placeholder="演示密码 Demo#2026"
              onChange={e => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
            <button
              type="button"
              className="password-toggle-btn"
              aria-label={showPassword ? '隐藏密码' : '显示密码'}
              onClick={() => setShowPassword(v => !v)}
            >
              <MobileIcon name={showPassword ? 'eye-off' : 'eye'} size={18} />
            </button>
          </div>
        </label>

        <button
          className="primary w-full"
          disabled={disabled || !(account || username.trim()) || !password}
          aria-busy={pending === 'login'}
        >
          {pending === 'login' ? '正在验证并登录…' : '安全登录'}
        </button>
      </form>

      {onClose && (
        <button type="button" className="secondary w-full" onClick={onClose} disabled={disabled}>
          返回当前账户
        </button>
      )}
    </section>
  )
}
