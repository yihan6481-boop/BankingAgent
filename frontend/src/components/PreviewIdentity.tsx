import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Preview, ReadEnvelope } from '../integrationTypes'

export type RecipientSummary = { sid: string; taskId: string; previewId: string; name: string }

// Only authenticated existing reads; never opt into additional query permission.
export function PreviewIdentity({ sid, taskId, preview, onRecipient }: {
  sid: string
  taskId: string
  preview: Preview
  onRecipient?: (value: RecipientSummary) => void
}) {
  const args = preview.requested_arguments
  const key = JSON.stringify([sid, taskId, preview.preview_id, args])
  const [loaded, setLoaded] = useState<{ key: string; rows: { label: string; name: string; account?: string; reference?: string }[] } | null>(null)
  useEffect(() => {
    let live = true
    setLoaded(null)
    if (args.recipient_id != null) {
      onRecipient?.({ sid, taskId, previewId: preview.preview_id, name: '' })
    }
    const specs = [
      { id: args.from_card_id ?? args.card_id, tool: 'get_cards', kind: 'card_list', field: 'card_id', label: args.from_card_id != null ? '付款账户' : '操作账户', format: (v: any) => ({ name: v.bank_name, account: v.masked_card_number, reference: `银行卡编号 ${v.card_id}` }) },
      { id: args.recipient_id, tool: 'get_transfer_recipients', kind: 'recipient_list', field: 'recipient_id', label: '收款人', format: (v: any) => ({ name: `${v.name} · ${v.bank_name}`, account: v.masked_account, reference: `收款人编号 ${v.recipient_id}` }) },
      { id: args.product_id, tool: 'get_wealth_products', kind: 'wealth_product_list', field: 'product_id', label: '产品', format: (v: any) => ({ name: v.name }) },
      { id: args.holding_id, tool: 'get_wealth_holdings', kind: 'wealth_holding_list', field: 'holding_id', label: '持仓产品', format: (v: any) => ({ name: v.product_name }) },
    ].filter(s => s.id !== undefined && s.id !== null)
    void Promise.all(specs.map(async s => {
      let out: ReadEnvelope | null = null
      try { out = await api.read(sid, s.tool, {}) } catch { /* Preview stays usable. */ }
      const result = out?.result
      const item = result?.kind === s.kind && Array.isArray(result.data)
        ? result.data.find(v => (v as unknown as Record<string, unknown>)[s.field] === s.id) : null
      if (live && item && s.kind === 'recipient_list') {
        onRecipient?.({ sid, taskId, previewId: preview.preview_id, name: s.format(item).name })
      }
      return { label: s.label, ...(item ? s.format(item) : { name: '详细信息暂不可用', reference: `${s.label}编号 ${s.id}` }) }
    })).then(rows => { if (live) setLoaded({ key, rows }) })
    return () => { live = false }
  }, [key, onRecipient])
  if (loaded?.key !== key) return <p className="muted-copy" role="status">正在读取操作对象信息…</p>
  if (!loaded.rows.length) return null
  const paying = loaded.rows.find(row => row.label === '付款账户')?.account?.match(/\d{4}$/)?.[0]
  const receiving = loaded.rows.find(row => row.label === '收款人')?.account?.match(/\d{4}$/)?.[0]
  return <>
    <dl className="secure-parameters preview-identity" aria-label="操作对象信息">
      {loaded.rows.map(({ label, name, account, reference }) => <div key={label}>
        <dt>{label}</dt>
        <dd><strong>{name}</strong>{account && <span className="preview-account">{account}</span>}
          {reference && <small>{reference}</small>}
        </dd>
      </div>)}
    </dl>
    {paying && paying === receiving && <p className="task-notice">付款账户和收款账户的尾号相同。请按上方角色分别核对姓名、银行和编号。</p>}
  </>
}
