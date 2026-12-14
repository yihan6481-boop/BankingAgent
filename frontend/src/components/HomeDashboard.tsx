import { useEffect, useState } from 'react'
import { api } from '../api'
import type { TaskView } from '../integrationTypes'
import type { CardItem } from '../types'
import { MobileIcon } from './MobileIcon'
import { Skeleton } from './ui/Skeleton'

type Shortcut = 'transfer' | 'bill' | 'billvision' | 'wealth' | 'payments'
const yuan = (v: number) => '¥ ' + v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function HomeDashboard({
  sid,
  name,
  disabled,
  onShortcut,
  onChat,
  onBills,
  tasks,
  onTasks,
}: {
  tasks: TaskView[]
  onTasks: () => void
  sid: string
  name: string
  disabled: boolean
  onShortcut: (target: Shortcut) => void
  onChat: (prompt?: string) => void
  onBills: () => void
}) {
  const [cards, setCards] = useState<CardItem[] | null>(null)
  const [hide, setHide] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let alive = true
    setCards(null)
    setError('')
    setBusy(true)
    void api
      .read(sid, 'get_cards', {})
      .then(out => {
        if (!alive) return
        if (out.status === 'failed' || out.result?.kind !== 'card_list') {
          setError(out.message || '账户数据暂不可用')
          return
        }
        setCards(out.result.data)
      })
      .catch(() => {
        if (alive) setError('无法读取账户数据，请检查连接后重试。')
      })
      .finally(() => {
        if (alive) setBusy(false)
      })
    return () => {
      alive = false
    }
  }, [sid, retry])

  const sum = cards?.reduce((value, card) => value + card.balance, 0)
  const pendingTasks = tasks.filter(t => !['completed', 'cancelled'].includes(t.status)).slice(0, 3)

  return (
    <section className="mobile-page home-page" aria-label="银行首页">
      <div>
        <div className="eyebrow">PRIVATE BANKING WORKSPACE</div>
        <h1 className="mobile-heading">你好，{name}</h1>
      </div>

      <div className="home-hero-grid">
        <div className="asset-card" aria-busy={busy}>
          <div className="asset-label">
            <span>银行卡余额合计</span>
            <MobileIcon name="cards" size={18} />
          </div>
          <div className="asset-value" aria-label="银行卡余额">
            {hide ? (
              '¥ ••••••'
            ) : cards ? (
              yuan(sum || 0)
            ) : busy ? (
              <Skeleton width="62%" height={34} />
            ) : (
              '暂无数据'
            )}
          </div>
          <div className="asset-bottom">
            <span>{cards ? `${cards.length} 张银行卡 · 仅已读取卡片余额` : error ? '账户查询未完成' : '模拟银行账户'}</span>
            <button
              type="button"
              className="asset-hide"
              onClick={() => setHide(v => !v)}
              aria-label={hide ? '显示金额' : '隐藏金额'}
            >
              <MobileIcon name={hide ? 'eye-off' : 'eye'} size={15} />
              {hide ? '显示' : '隐藏'}
            </button>
          </div>
          {error && (
            <div role="alert" className="mt-2">
              <p className="asset-error">{error}</p>
              <button className="secondary mt-2" disabled={busy} onClick={() => setRetry(v => v + 1)}>
                重试账户查询
              </button>
            </div>
          )}
        </div>

        <div className="ai-entry">
          <div>
            <div className="promo-title">
              <span className="spark-square">
                <MobileIcon name="spark" size={18} weight="fill" />
              </span>
              你的 AI 银行助手
            </div>
            <p className="muted-copy mt-2">不用翻找复杂菜单，说出目标即可查询分析或生成待确认交易预览。</p>
          </div>
          <div className="space-y-2">
            <button type="button" disabled={disabled} className="prompt-tile" onClick={() => onChat('帮我分析本月的消费')}>
              <span>帮我分析本月消费</span>
              <MobileIcon name="arrow" size={16} />
            </button>
            <button type="button" disabled={disabled} className="prompt-tile" onClick={() => onChat()}>
              <span>打开对话并输入自己的需求</span>
              <MobileIcon name="arrow" size={16} />
            </button>
          </div>
        </div>
      </div>

      <div className="quick-grid" aria-label="快捷业务">
        {(
          [
            ['transfer', 'transfer', '转账'],
            ['bill', 'receipt', '账单'],
            ['billvision', 'camera', '识图'],
            ['wealth', 'wallet', '理财'],
            ['payments', 'file-text', '缴费'],
          ] as const
        ).map(([target, icon, title]) => (
          <button
            key={target}
            type="button"
            disabled={disabled}
            onClick={() => (target === 'bill' ? onBills() : onShortcut(target))}
            className="quick-item"
          >
            <span className="quick-graphic">
              <MobileIcon name={icon} size={21} />
            </span>
            <span>{title}</span>
          </button>
        ))}
      </div>

      <div className="section-head">
        <h2>待处理任务</h2>
        <button type="button" onClick={onTasks}>
          查看全部任务
          <MobileIcon name="chevron" size={14} />
        </button>
      </div>
      <div className="white-tile space-y-2">
        {pendingTasks.length > 0 ? (
          pendingTasks.map(t => (
            <button key={t.task.task_id} className="prompt-tile" onClick={onTasks}>
              <span>{t.task.contract.goal}</span>
              <MobileIcon name="chevron" size={16} />
            </button>
          ))
        ) : (
          <p className="muted-copy m-0">当前没有待处理任务。</p>
        )}
      </div>

      <div className="section-head">
        <h2>交易查询</h2>
        <button type="button" onClick={onBills}>
          查看账单
          <MobileIcon name="chevron" size={14} />
        </button>
      </div>
      <div className="empty-ledger">
        <MobileIcon name="receipt" size={24} />
        <div>
          <strong>真实流水请在账单页查看</strong>
          <p>选择月份查询银行流水；上传图片账单单独管理。</p>
        </div>
      </div>
      <p className="mobile-footnote">当前为模拟银行测试环境。账户数据按当前登录身份从后端读取。</p>
    </section>
  )
}
