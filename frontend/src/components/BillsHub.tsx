import { useLayoutEffect, useRef, useState } from 'react'
import { request } from '../api/client'
import { api } from '../api'
import type { CategorySpendingData, MonthlySpendingData, UiResult } from '../types'
import { ResultCardRenderer } from './cards/ResultCardRenderer'
import { TransactionDetail } from './TransactionDetail'
import { MobileIcon } from './MobileIcon'
import { Skeleton } from './ui/Skeleton'

function currentMonth() {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit' }).format(
    new Date(),
  )
}
const yuan = (num: number) => '¥' + num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const categoryNames = new Map([
  ['groceries', '食品杂货'], ['transport', '交通'], ['transportation', '交通'], ['food', '餐饮'],
  ['dining', '餐饮'], ['shopping', '购物'], ['entertainment', '娱乐'], ['utilities', '生活缴费'],
  ['housing', '住房'], ['healthcare', '医疗健康'], ['medical', '医疗健康'], ['education', '教育'],
  ['travel', '旅行'], ['subscriptions', '订阅'], ['subscription', '订阅'], ['transfer', '转账'],
  ['wealth_buy', '理财申购'], ['investment', '投资'], ['other', '其他'], ['unknown', '未分类'],
])

export function BillsHub({
  sid,
  busy,
  onBusiness,
  onChat,
  onPayments,
}: {
  sid: string
  busy: boolean
  onShowResult: (tool: string, args: Record<string, string>) => Promise<void>
  onBusiness: () => void
  onChat: (q: string) => void
  onPayments?: () => void
}) {
  const [selectedTransaction, setSelectedTransaction] = useState<number | null>(null)
  const [month, setMonth] = useState(currentMonth)
  const [refresh, setRefresh] = useState(0)
  const validMonth = /^\d{4}-(0[1-9]|1[0-2])$/.test(month)
  const generation = useRef(0)
  const [summaryError, setSummaryError] = useState('')
  const [summary, setSummary] = useState<{
    income_cents: number
    expense_cents: number
    refund_cents: number
    count: number
  } | null>(null)
  useLayoutEffect(() => {
    let live = true
    setSummary(null)
    setSummaryError('')
    if (!validMonth) return
    void request<any>(`/me/mobile/monthly-summary?month=${month}`, sid)
      .then(v => {
        if (live) setSummary(v)
      })
      .catch(e => {
        if (live) setSummaryError(e.message || '收支概况读取失败，请重试。')
      })
    return () => {
      live = false
    }
  }, [sid, month, refresh, validMonth])

  const [spending, setSpending] = useState<MonthlySpendingData | null>(null)
  const [categories, setCategories] = useState<CategorySpendingData | null>(null)
  const [ledger, setLedger] = useState<UiResult | null>(null)
  const [categoryError, setCategoryError] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  useLayoutEffect(() => {
    const id = ++generation.current
    setPending(validMonth)
    setSpending(null)
    setCategories(null)
    setLedger(null)
    setSelectedTransaction(null)
    setCategoryError('')
    setError('')
    if (!validMonth) return
    void load()
    return () => { generation.current++ }

    async function load() {
      try {
        const data = await api.read(sid, 'get_monthly_spending', { month })
        if (generation.current !== id) return
        if (data.error?.code === 'query_authorization_required') {
          setError('此项查询需要单次授权，请使用下方“完整账单业务”入口。')
          return
        }
        if (data.status === 'failed' || data.result?.kind !== 'monthly_spending') {
          setError(data.message || '查询未完成')
          return
        }
        setSpending(data.result.data)
      } catch (e) {
        if (generation.current === id) setError(e instanceof Error ? e.message : '账单连接失败，请重试。')
        return
      } finally {
        if (generation.current === id) setPending(false)
      }
      try {
        const c = await api.read(sid, 'get_category_spending', { month })
        if (generation.current !== id) return
        if (c.error?.code === 'query_authorization_required') setCategoryError('分类查询需要单次授权，请进入完整账单业务。')
        else if (c.result?.kind === 'category_spending' && c.status === 'success') setCategories(c.result.data)
        else setCategoryError('部分数据：月度支出已读取，分类查询未完成。请重试查询。')
      } catch {
        if (generation.current === id) setCategoryError('部分数据：分类连接失败，月度支出仍可查看。')
      }
    }
  }, [sid, month, refresh, validMonth])

  const categoriesList = categories
    ? Object.entries(categories.categories)
        .sort((a, b) => b[1].amount - a[1].amount)
        .slice(0, 5)
    : []
  const max = Math.max(...categoriesList.map(c => c[1].amount), 1)

  return (
    <section className="mobile-page bills-page" aria-label="财务账单">
      <div>
        <div className="eyebrow">SPENDING INSIGHTS</div>
        <h1 className="mobile-heading">账单与分析</h1>
        <p className="muted-copy">
          来源：模拟银行流水 · 全部银行卡。资金支出包含消费、转账与申购；退款和赎回计入收入。上传账单独立查询。
        </p>
      </div>

      <div className="white-tile filter-tile">
        <label htmlFor="bill-month">账单月份</label>
        <input
          id="bill-month"
          aria-label="账单月份"
          type="month"
          value={month}
          onChange={e => setMonth(e.target.value)}
        />
        <button className="mobile-primary" disabled={busy || pending || !validMonth} aria-busy={pending} onClick={() => setRefresh(v => v + 1)}>
          {pending ? '查询中…' : '查询账单'}
        </button>
      </div>

      {summary && (
        <div className="summary-tiles" aria-label="月份收支统计">
          <div className="white-tile">
            <span>收入（含退款与赎回）</span>
            <strong className="summary-income">{yuan(summary.income_cents / 100)}</strong>
          </div>
          <div className="white-tile">
            <span>资金支出（含转账与申购）</span>
            <strong>{yuan(summary.expense_cents / 100)}</strong>
          </div>
          <p className="summary-meta">
            {summary.count} 笔已发生交易 · 退款 ¥{(summary.refund_cents / 100).toFixed(2)}
          </p>
        </div>
      )}

      {summaryError && <div className="mobile-warning" role="alert">{summaryError}</div>}
      {error && (
        <div className="mobile-warning" role="alert">
          {error}
        </div>
      )}

      {pending ? (
        <div className="white-tile space-y-3" aria-busy="true">
          <Skeleton width="45%" height={20} />
          <Skeleton width="75%" height={28} />
          <Skeleton width="100%" height={12} />
          <Skeleton width="86%" height={12} />
        </div>
      ) : spending ? (
        <>
          <div className="summary-tiles">
            <div className="white-tile">
              <span>资金支出合计</span>
              <strong>{yuan(spending.total_spending)}</strong>
            </div>
            <div className="white-tile">
              <span>支出交易数</span>
              <strong>{spending.transaction_count} 笔</strong>
            </div>
          </div>
          <div className="white-tile chart-tile">
            <div className="section-head no-margin">
              <h2>支出最高的前五分类</h2>
              <span>{spending.month}</span>
            </div>
            {categoryError && (
              <p role="alert" className="mobile-warning">
                {categoryError}
              </p>
            )}
            {categoriesList.length ? (
              categoriesList.map(([name, stat]) => {
                const share = spending.total_spending > 0 ? ((stat.amount / spending.total_spending) * 100).toFixed(1) : '0.0'
                return (
                  <div className="spend-row" key={name}>
                    <div>
                      <span>{categoryNames.get(name.toLowerCase()) || name}</span>
                      <span className="spend-row-meta">
                        <span className="spend-row-share">{share}%</span>
                        <strong>{yuan(stat.amount)}</strong>
                      </span>
                    </div>
                    <div className="progress-track">
                      <span style={{ width: `${Math.max(0, Math.min(100, (stat.amount / max) * 100))}%` }} />
                    </div>
                  </div>
                )
              })
            ) : (
              !categoryError && <p className="muted-copy" role="status">{categories ? '没有可展示的分类数据。' : '分类加载中…'}</p>
            )}
          </div>
        </>
      ) : (
        <div className="white-tile bills-empty">
          <MobileIcon name="chart" size={30} />
          <strong>{error ? '账单暂不可用' : '请选择账单月份'}</strong>
          <p>查询成功后展示支出统计与前五分类分布。</p>
        </div>
      )}

      <div className="white-tile bill-action-list">
        <button
          disabled={busy || pending || !validMonth}
          onClick={async () => {
            const id = generation.current
            setPending(true)
            setError('')
            try {
              const out = await api.read(sid, 'get_transactions_by_month', { month })
              if (generation.current !== id) return
              if (out.status === 'success' && out.result?.kind === 'transaction_list') setLedger(out.result)
              else
                setError(
                  out.error?.code === 'query_authorization_required'
                    ? '流水查询需要授权，请进入完整账单业务。'
                    : out.message || '流水查询失败',
                )
            } catch {
              if (generation.current === id) setError('流水连接失败，请重试。')
            } finally {
              if (generation.current === id) setPending(false)
            }
          }}
        >
          <MobileIcon name="receipt" size={20} />
          <span>查看该月交易流水</span>
          <MobileIcon name="chevron" size={16} />
        </button>
        <button
          disabled={busy || pending || !validMonth}
          onClick={() => onChat(`分析${month}银行流水的收入、支出和主要消费类别，不包含上传账单`)}
        >
          <MobileIcon name="spark" size={20} />
          <span>让 AI 助手解读{month === currentMonth() ? '本月' : month}收支</span>
          <MobileIcon name="chevron" size={16} />
        </button>
        {onPayments && (
          <button disabled={busy || pending} onClick={onPayments}>
            <MobileIcon name="file-text" size={20} />
            <span>缴费单据核对与凭证对账</span>
            <MobileIcon name="chevron" size={16} />
          </button>
        )}
        <button disabled={busy || pending} onClick={onBusiness}>
          <MobileIcon name="wallet" size={20} />
          <span>完整账单业务与授权</span>
          <MobileIcon name="chevron" size={16} />
        </button>
      </div>

      {spending?.transaction_count === 0 && <p className="task-notice">该月在当前口径下无支出记录。</p>}
      {ledger && (
        <div className="mt-2 space-y-2">
          <h2 className="font-semibold text-base">{month} · 银行流水</h2>
          <ResultCardRenderer result={ledger} onTransaction={setSelectedTransaction} />
          {ledger.kind === 'transaction_list' && ledger.data.length === 0 && (
            <p className="task-notice">该月没有银行流水。</p>
          )}
        </div>
      )}

      <p className="mobile-footnote">
        来源：本地模拟交易，包含按九月密度生成的历史；非真实银行导入。全部明细、收支统计与助手使用同一交易表，未来情景不计入已发生金额。
      </p>
      {selectedTransaction !== null && (
        <TransactionDetail sid={sid} id={selectedTransaction} onClose={() => setSelectedTransaction(null)} />
      )}
    </section>
  )
}
