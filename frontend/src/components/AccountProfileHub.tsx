import { useEffect, useState } from 'react'
import { MobileIcon } from './MobileIcon'
import type { MobileIconName } from './MobileIcon'
import { api } from '../api'
import type { CardItem } from '../types'
import { CardActivity } from './CardActivity'
import { Skeleton } from './ui/Skeleton'

const yuan = (n: number) => n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function ProfileHub({
  sid,
  name,
  sessionCount,
  taskCount,
  busy,
  onOpen,
  onLogout,
  onSupport,
}: {
  sid: string
  name: string
  sessionCount: number
  taskCount: number
  busy: boolean
  onOpen: (page: 'memory' | 'tasks' | 'security' | 'business' | 'sessions' | 'payments' | 'bills') => void
  onLogout: () => void
  onSupport: () => void
}) {
  const [cards, setCards] = useState<CardItem[] | null>(null),
    [hidden, setHidden] = useState(false),
    [error, setError] = useState(''),
    [selected, setSelected] = useState<CardItem | null>(null),
    [retry, setRetry] = useState(0)
  const [monthly, setMonthly] = useState<{ income: number; expense: number } | null>(null)
  const [activity, setActivity] = useState(false),
    [updatedAt, setUpdatedAt] = useState('')

  useEffect(() => {
    let live = true
    const now = new Date(),
      month = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit' }).format(
        now,
      )
    void api
      .analysis(sid, 'get_monthly_cash_flow_report', { month })
      .then(v => {
        const r = v.analyses[0]?.result as any
        if (live && !v.error && r?.totals && Number.isFinite(r.totals.income) && Number.isFinite(r.totals.expense))
          setMonthly(r.totals)
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [sid])

  useEffect(() => {
    let live = true
    void api
      .read(sid, 'get_cards', {})
      .then(v => {
        if (!live) return
        if (v.result?.kind === 'card_list') {
          setError('')
          setCards(v.result.data)
          setUpdatedAt(new Date().toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai' }))
        } else setError(v.message)
      })
      .catch(() => {
        if (live) setError('账户暂时无法读取，请重试。')
      })
    return () => {
      live = false
    }
  }, [sid, retry])

  const items: [MobileIconName, string, string, 'memory' | 'tasks' | 'security' | 'sessions'][] = [
    ['tasks', '我的待办与回执', '核对待办、历史任务与真实结果', 'tasks'],
    ['memory', '记忆与偏好', '管理保存、使用与删除范围', 'memory'],
    ['chat', '历史对话', '打开记录或建立新对话', 'sessions'],
    ['shield', '安全中心', '支付密码、手势与数据安全设置', 'security'],
  ]

  return (
    <section className="mobile-page profile-page" aria-label="个人中心">
      <div className="profile-hero">
        <div className="profile-avatar">
          <MobileIcon name="user" size={26} weight="fill" />
        </div>
        <strong>{name}</strong>
        <button className="plain-icon" aria-label="客服与反馈" title="联系人工客服" onClick={onSupport}>
          <MobileIcon name="headset" size={22} />
        </button>
        <button className="plain-icon" aria-label="设置" title="打开安全中心" onClick={() => onOpen('security')}>
          <MobileIcon name="settings" size={22} />
        </button>
      </div>

      <section className="account-overview">
        <div className="overview-title">
          <h2>账户总览</h2>
          <button
            className="plain-icon"
            aria-label={hidden ? '显示金额' : '隐藏金额'}
            title={hidden ? '显示金额' : '隐藏金额'}
            onClick={() => setHidden(!hidden)}
          >
            <MobileIcon name={hidden ? 'eye-off' : 'eye'} size={20} />
          </button>
        </div>
        <p>银行卡余额合计</p>
        <div className="account-total" aria-label="银行卡余额">
          {hidden ? '¥ ••••••' : cards ? '¥ ' + yuan(cards.reduce((n, c) => n + c.balance, 0)) : <Skeleton width="52%" height={32} />}
        </div>
        {updatedAt && (
          <p className="snapshot-time">
            {error ? '上次快照' : '查询于'} {updatedAt} · 余额以重新查询结果为准
          </p>
        )}
        {error && (
          <p role="alert" className="mobile-error">
            <span>{error}</span>
            <button
              onClick={() => {
                setError('')
                setRetry(v => v + 1)
              }}
            >
              重试
            </button>
          </p>
        )}
        <div className="card-list-heading">
          <h2>我的银行卡</h2>
          <span>{cards ? `${cards.length} 张` : '读取中'}</span>
        </div>
        <div className="my-cards">
          {cards
            ? cards.map((c, i) => (
                <button
                  key={c.card_id}
                  onClick={() => {
                    setSelected(c)
                    setActivity(false)
                  }}
                >
                  <span className={`mini-bank-card tone-${i % 3}`}>
                    <MobileIcon name="cards" size={20} />
                  </span>
                  <span>
                    <strong>{c.bank_name}</strong>
                    <small>
                      尾号 {c.masked_card_number.slice(-4)}
                      {hidden ? '' : ' · ¥ ' + yuan(c.balance)}
                    </small>
                  </span>
                  <MobileIcon name="chevron" size={16} />
                </button>
              ))
            : !error && <Skeleton width="100%" height={60} />}
        </div>
      </section>

      <button className="profile-income" onClick={() => onOpen('bills')}>
        <span className="profile-menu-icon">
          <MobileIcon name="chart" size={22} />
        </span>
        <span>
          <strong>本月收支</strong>
          <small>
            {monthly && !hidden
              ? `收入 ¥${yuan(monthly.income)} · 支出 ¥${yuan(monthly.expense)}`
              : '查看本月收入与支出情况'}
          </small>
        </span>
        <MobileIcon name="chevron" size={16} />
      </button>

      <div className="profile-menu">
        {items.map(([icon, label, desc, page]) => (
          <button key={page} type="button" onClick={() => onOpen(page)}>
            <span className="profile-menu-icon">
              <MobileIcon name={icon} size={20} />
            </span>
            <span className="profile-menu-text">
              <strong>{label}</strong>
              <small>{desc}</small>
            </span>
            <MobileIcon name="chevron" size={16} />
          </button>
        ))}
      </div>

      <button className="logout-button" disabled={busy} onClick={onLogout}>
        <MobileIcon name="logout" size={18} />
        退出登录
      </button>
      <span className="sr-only">
        {sessionCount} 个本地会话，{taskCount} 条服务端任务
      </span>

      {selected && (
        <div className="modal-shade" onClick={() => setSelected(null)}>
          <section
            className="detail-dialog"
            role="dialog"
            aria-modal="true"
            aria-label="银行卡详情"
            onClick={e => e.stopPropagation()}
          >
            <button className="dialog-close" aria-label="关闭银行卡详情" onClick={() => setSelected(null)}>
              ×
            </button>
            <span className="detail-symbol">
              <MobileIcon name="cards" size={30} />
            </span>
            <h2>{selected.bank_name}</h2>
            <p>{selected.masked_card_number}</p>
            <p>当前可用余额</p>
            <strong className="detail-balance">{hidden ? '••••••' : '¥ ' + yuan(selected.balance)}</strong>
            <dl>
              <dt>状态</dt>
              <dd>{selected.status === 'normal' ? '正常' : selected.status === 'lost' ? '已挂失' : '已冻结'}</dd>
              <dt>每日转账限额</dt>
              <dd>¥ {yuan(selected.daily_limit)}</dd>
            </dl>
            {activity && <CardActivity sid={sid} cardId={selected.card_id} />}
            <button className="primary full-width" onClick={() => setActivity(!activity)}>
              {activity ? '收起交易明细' : '查看本卡交易明细'}
            </button>
            <button
              className="secondary full-width"
              onClick={() => {
                setSelected(null)
                onOpen('business')
              }}
            >
              限额与挂失管理
            </button>
          </section>
        </div>
      )}
    </section>
  )
}
