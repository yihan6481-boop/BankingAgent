// Run with node --test tests/assistant-regression.mjs from frontend/.
import { after, test } from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
import { createServer } from 'vite'
import React, { act } from 'react'

const dom = new JSDOM('<div id="app"></div>', { url: 'http://localhost/' })
const { window } = dom
Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true })
const { createRoot } = await import('react-dom/client')
const server = await createServer({
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true, include: [] },
})
after(async () => {
  await server.close()
  window.close()
})
const load = name => server.ssrLoadModule('/src/components/' + name)
const container = document.querySelector('#app')

test('masked accounts and amounts stay intact alongside bold text', async () => {
  const { SafeMarkdown } = await load('SafeMarkdown.tsx')
  const root = createRoot(container)
  const text = '- **** **** **** 0901 **可用余额** ¥123,456.78'
  await act(() => root.render(React.createElement(SafeMarkdown, { text })))
  assert.equal(container.querySelector('strong').textContent, '可用余额')
  assert.equal(container.querySelector('.message-bullet').children.length, 2)
  assert.equal(container.querySelector('.message-bullet').lastChild.textContent, '**** **** **** 0901 可用余额 ¥123,456.78')
  await act(() => root.unmount())
})

test('cancellation requires the same waiting transfer and its next revision', async () => {
  const { cancellationMessage, CANCEL_UNCONFIRMED, clearCancelledPreview, preserveCancelledPreview } = await load('taskCancellation.ts')
  const step = { step_id: 's', tool_name: 'transfer_money', result: null, error_code: null }
  const snapshot = (status, revision, stepStatus) => ({
    status, revision,
    task: { task_id: 'a', status, current_step_id: 's', steps: [{ ...step, status: stepStatus }] },
  })
  const before = snapshot('waiting', 4, 'waiting_confirmation')
  const after = snapshot('cancelled', 5, 'cancelled')
  const stale = { task: { task: before, preview: {}, challenge: {} } }
  const cancelled = clearCancelledPreview(stale, after)
  assert.equal(cancelled.task.preview, null)
  assert.equal(cancelled.task.challenge, null)
  assert.equal(preserveCancelledPreview(cancelled, stale).task.task.status, 'cancelled')
  const other = { task: { task: { ...before, task: { ...before.task, task_id: 'b' } } } }
  assert.equal(preserveCancelledPreview(cancelled, other), other)
  assert.match(cancellationMessage('a', after, before), /未扣款/)
  assert.equal(cancellationMessage('b', after, before), CANCEL_UNCONFIRMED)
  assert.equal(cancellationMessage('a', null, before), CANCEL_UNCONFIRMED)
  assert.equal(cancellationMessage('a', { ...after, status: 'manual' }, before), CANCEL_UNCONFIRMED)
  assert.doesNotMatch(cancellationMessage('a', { ...after, revision: 7 }, before), /未扣款/)
})

test('bill month races, partial results, authorization, failures and retry', async () => {
  const { BillsHub } = await load('BillsHub.tsx')
  const original = globalThis.fetch
  const requests = []
  globalThis.fetch = (url, options) => new Promise((resolve, reject) => {
    const body = JSON.parse(options.body || '{}')
    requests.push({
      tool: body.tool || 'summary', month: body.arguments?.month || url.split('month=')[1],
      done: value => resolve(Response.json(value)), reject,
    })
  })
  const root = createRoot(container)
  try {
    await act(() => root.render(React.createElement(BillsHub, { sid: 'synthetic', busy: false })))
    const input = container.querySelector('#bill-month')
    const month = input.value === '2025-03' ? '2025-02' : '2025-03'
    const switchMonth = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    const refresh = () => act(() => container.querySelector('.filter-tile button').click())
    const spending = amount => ({ status: 'success', result: {
      kind: 'monthly_spending', data: { month, total_spending: amount, transaction_count: 1 },
    } })
    const summary = cents => ({ income_cents: cents, expense_cents: cents, count: 1, refund_cents: 0 })
    assert.equal(requests.length, 2)
    await act(() => {
      switchMonth.call(input, month)
      input.dispatchEvent(new window.Event('input', { bubbles: true }))
    })
    assert.equal(requests[3].month, month)
    await act(() => {
      requests[2].done(summary(2563))
      requests[3].done(spending(25.63))
    })
    assert.match(container.textContent, /25\.63/)
    assert.equal(requests[4].tool, 'get_category_spending')
    await act(() => {
      requests[0].done(summary(9941))
      requests[1].done(spending(99.41))
      requests[4].reject(new Error('offline'))
    })
    assert.doesNotMatch(container.textContent, /99\.41/)
    assert.match(container.textContent, /分类连接失败/)
    await refresh()
    await act(() => {
      requests[5].done(summary(2563))
      requests[6].done({ status: 'failed', error: { code: 'query_authorization_required' } })
    })
    assert.match(container.textContent, /需要单次授权/)
    assert.equal(requests.length, 7)
    await refresh()
    await act(() => {
      requests[7].done(summary(2563))
      requests[8].done(spending(25.63))
    })
    await act(() => requests[9].done({ status: 'success', result: {
      kind: 'category_spending', data: { categories: { Groceries: { amount: 25.63 } } },
    } }))
    assert.match(container.textContent, /食品杂货/)
    assert.doesNotMatch(container.textContent, /需要单次授权|连接失败/)
  } finally {
    globalThis.fetch = original
    await act(() => root.unmount())
  }
})
