import type { ChatMessage } from '../store/useChat'
import { ResultCardRenderer } from './cards/ResultCardRenderer'
import { TaskTimeline } from './cards/InteractionCards'
import { StructuredData } from './StructuredData'
import { readableReply } from './replyPresentation'
import { SafeMarkdown } from './SafeMarkdown'
import { SubscriptionAuthorization } from './SubscriptionAuthorization'
import { MobileIcon } from './MobileIcon'
import { KBCitations } from './KBCitations'

const toolLabels: Record<string, string> = {
  cards_balance: '银行卡余额',
  get_cards: '银行卡',
  get_transfer_recipients: '收款人',
  recipient_candidates: '收款人',
  get_monthly_spending: '月度支出',
  get_category_spending: '支出分类',
  get_transactions_by_month: '交易流水',
  get_monthly_cash_flow_report: '月度收支',
  get_annual_cash_flow_report: '年度收支',
  get_active_subscriptions: '有效订阅',
  get_monthly_subscription_cost: '订阅费用',
  get_wealth_products: '理财产品',
  get_wealth_holdings: '理财持仓',
  get_risk_profile: '风险等级',
  query_execute: '账单查询',
  query_data: '账单查询',
  query_uploaded_bills: '已确认上传账单',
  kb_search: '银行知识库',
  task_prepare: '交易准备',
  task_cancel: '取消任务',
}

export function MessageBubble({ message, onNext }: { message: ChatMessage; onNext?: () => void }) {
  if (message.role === 'user') {
    return (
      <div className="chat-user-row" data-message-id={message.id}>
        <div className="chat-user-bubble">{message.text}</div>
        {(message.canInspect ||
          message.delivery === 'uncertain' ||
          message.delivery === 'rejected' ||
          message.onResume) && (
          <div className="chat-delivery" role="status">
            <p>
              {message.deliveryMessage ||
                (message.delivery === 'rejected'
                  ? '本次消息未受理，可以重新发送。'
                  : message.delivery === 'uncertain'
                    ? '回复连接未完成，点击读取本条消息状态（仅查询，不重发扣款）。'
                    : '可读取本条消息的处理结果。')}
            </p>
            <div className="chat-delivery-actions" aria-busy={message.recoveryBusy}>
              {message.delivery === 'rejected' ? (
                <>
                  <button disabled={message.recoveryBusy} onClick={message.onResume}>
                    重新发送
                  </button>
                  <button disabled={message.recoveryBusy} onClick={message.onEdit}>
                    编辑消息
                  </button>
                </>
              ) : (
                <>
                  <button disabled={message.recoveryBusy} onClick={message.onRetry}>
                    {message.recoveryBusy ? '正在核实…' : '读取本条状态'}
                  </button>
                  {(message.onResume || message.delivery === 'uncertain') && (
                    <details>
                      <summary>更多恢复选项</summary>
                      <p>先核实原轮次；继续恢复沿用原身份，不会新建付款。</p>
                      {message.onResume && (
                        <button disabled={message.recoveryBusy} onClick={message.onResume}>
                          继续恢复原轮次
                        </button>
                      )}
                      {message.delivery === 'uncertain' && (
                        <button disabled={message.recoveryBusy} onClick={message.onEdit}>
                          取回消息草稿
                        </button>
                      )}
                    </details>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    )
  }

  const text = readableReply(message)
  return (
    <div
      className="chat-agent-message"
      data-message-id={message.id}
      data-streaming={message.streaming || undefined}
    >
      {message.historical && (
        <p className="text-[11px] text-slate-400">历史对话 · 金融数据需要重新查询</p>
      )}
      {!!message.tools?.length && (
        <ul className="stream-tools" aria-label="业务工具状态">
          {message.tools.map(tool => {
            const tone =
              tool.status === 'started'
                ? message.streaming
                  ? 'pending'
                  : 'warning'
                : tool.outcome === 'completed'
                  ? 'success'
                  : 'warning'
            const status =
              tool.status === 'started'
                ? message.streaming
                  ? '处理中'
                  : '状态待核实'
                : tool.outcome === 'completed'
                  ? '已完成'
                  : tool.outcome === 'failed'
                    ? '未完成'
                    : '已返回'
            return (
              <li key={tool.call_id} className="stream-pill" data-tone={tone}>
                <span className="stream-dot" aria-hidden="true" />
                <span>{toolLabels[tool.tool] || '业务工具'}</span>
                <span>· {status}</span>
              </li>
            )
          })}
        </ul>
      )}
      {message.pending && (
        <p className="chat-processing" role="status">
          <span className="stream-dot" aria-hidden="true" />
          正在处理并核验数据…
        </p>
      )}
      {text && (
        <div className={`chat-assistant-bubble ${message.error && !message.answerNotice ? 'chat-answer-error' : ''}`}>
          <SafeMarkdown text={text} />
        </div>
      )}
      {!!message.kbCitations?.length && <KBCitations citations={message.kbCitations} />}
      {message.grounding?.checked && (
        <p className="stream-pill" data-tone={message.grounding.matched ? 'success' : 'info'} role="status">
          <MobileIcon name="check-circle" size={14} weight="fill" />
          {message.grounding.matched ? '已核验 · 与业务数据一致' : '已核验 · 采用业务数据答复'}
        </p>
      )}
      {message.answerNotice && (
        <p className="chat-answer-notice" role="status">
          {message.answerNotice}
        </p>
      )}
      {message.taskNotice && <p className="task-notice" role="status">{message.taskNotice}</p>}
      {message.error && ['available', 'partial'].includes(message.queryStatus || '') && (
        <p className="chat-publication-note" role="status">
          {message.queryStatus === 'partial' ? '部分业务结果已取得' : '业务结果已取得'}；自然语言答复尚未完成，数据仍保留。
        </p>
      )}
      {message.queryAuthorization && <SubscriptionAuthorization {...message.queryAuthorization} />}
      {message.onRephrase && (
        <div className="chat-answer-retry">
          <button disabled={message.recoveryBusy} onClick={message.onRephrase}>
            {message.recoveryBusy ? '正在处理…' : '重新组织答复'}
          </button>
          <small>仅使用本轮已有证据，不重新执行业务。</small>
        </div>
      )}
      {message.streaming && !message.pending && (
        <small className="chat-publication-note" role="status">
          正在接收回复…
        </small>
      )}
      {message.interrupted && (
        <small className="stream-pill" data-tone="warning" role="status">
          <MobileIcon name="warning" size={14} weight="fill" />
          回复中断 · 请读取本条状态
        </small>
      )}
      {!!message.results?.length && (
        <section className="chat-result-details" aria-label="明细与统计口径">
          {message.results.map((r, i) =>
            r.business ? (
              <ResultCardRenderer key={i} result={r.business} />
            ) : (
              <StructuredData key={i} title={r.title} data={r.detail} onNext={onNext} />
            ),
          )}
        </section>
      )}
      {message.task && (
        <details className="dialogue-details">
          <summary>查看任务步骤进度</summary>
          <TaskTimeline task={message.task} />
        </details>
      )}
    </div>
  )
}
