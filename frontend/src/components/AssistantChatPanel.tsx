import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { ChatMessage } from '../store/useChat'
import { MessageBubble } from './MessageBubble'
import { MobileIcon } from './MobileIcon'
import { BrandMark } from './BrandMark'
import { createVoiceCapture } from './voiceSession'
import {
  createRecordedCapture,
  recordingMime,
  uploadRecording,
  voiceCapabilities,
  voiceMessage,
} from './recordedVoice'
import type { VoiceHandle, VoiceCapabilities } from './recordedVoice'
import { useReadingChrome } from '../hooks/useReadingChrome'
import type { ThemeMode } from '../hooks/useTheme'

export interface ChatHistoryProps {
  hasMore: boolean
  total: number | null
  modelWindow?: number | null
  loading: boolean
  onLoadEarlier: () => void
}

export function ChatPanel({
  messages,
  loading,
  onSend,
  mode,
  setMode,
  children,
  top,
  taskReview,
  composerTools,
  draft: input,
  setDraft: setInput,
  automatic = false,
  history,
  name = '你',
  onShortcut,
  onServices,
  onAttach,
  onSupport,
  onHistory,
  onProfile,
  onThemeToggle,
  theme = 'light',
  active = true,
  paused = false,
  sid = '',
  voiceScope = '',
  serverVoiceAvailable,
  recognitionAvailable,
  capabilitiesChecked = true,
  onReadingChange,
  onAccount,
  accountBusy = false,
  sendBlocked = false,
}: {
  draft: string
  setDraft: (value: string) => void
  messages: ChatMessage[]
  loading: boolean
  onSend: (text: string, onAccepted?: () => void) => Promise<unknown>
  mode: 'analysis' | 'action'
  setMode: (mode: 'analysis' | 'action') => void
  automatic?: boolean
  history?: ChatHistoryProps
  children?: ReactNode
  top?: ReactNode
  taskReview?: ReactNode
  composerTools?: ReactNode
  name?: string
  onShortcut?: (target: string) => void
  onServices?: () => void
  onAttach?: () => void
  onSupport?: () => void
  active?: boolean
  paused?: boolean
  sid?: string
  voiceScope?: string
  serverVoiceAvailable?: boolean
  recognitionAvailable?: boolean
  capabilitiesChecked?: boolean
  onReadingChange?: (hidden: boolean) => void
  onHistory?: () => void
  onProfile?: () => void
  onAccount?: () => void
  onThemeToggle?: () => void
  theme?: ThemeMode
  accountBusy?: boolean
  sendBlocked?: boolean
}) {
  const scroll = useRef<HTMLDivElement>(null),
    composing = useRef(false),
    submitting = useRef(false)
  const [voice, setVoice] = useState(false),
    [recording, setRecording] = useState(false),
    [voiceNote, setVoiceNote] = useState(''),
    [voiceBusy, setVoiceBusy] = useState(false)
  const [capabilities, setCapabilities] = useState<VoiceCapabilities | null>(null),
    [channel, setChannel] = useState<'browser' | 'recorded'>('browser')
  const [focused, setFocused] = useState(false),
    [ime, setIme] = useState(false),
    [pendingVoice, setPendingVoice] = useState('')
  const recognition = useRef<VoiceHandle | null>(null),
    startY = useRef(0),
    inputRef = useRef<HTMLInputElement>(null)
  const latest = useRef({ input, setInput, sid, voiceScope, active })
  latest.current = { input, setInput, sid, voiceScope, active }
  const latestMessage = messages[messages.length - 1]
  const last = latestMessage?.id,
    lastText = latestMessage?.text
  const sendDisabled = loading || paused || sendBlocked
  const follow = useRef(true)
  const chrome = useReadingChrome({
    feed: scroll,
    follow,
    pinned: focused || ime || voiceBusy,
    active,
    onChange: onReadingChange,
    contentKey: messages[0]?.id + ':' + last + ':' + lastText,
    historyLoading: history?.loading,
  })

  useEffect(() => {
    if (scroll.current && follow.current) {
      chrome.markProgrammatic()
      scroll.current.scrollTo({ top: scroll.current.scrollHeight, behavior: 'auto' })
    }
  }, [last, lastText, latestMessage?.tools, latestMessage?.grounding, latestMessage?.streaming])

  useEffect(
    () => () => {
      recognition.current?.cancel()
      recognition.current = null
    },
    [],
  )

  useEffect(() => {
    const e = scroll.current
    if (!e || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (follow.current) {
        chrome.markProgrammatic()
        e.scrollTop = e.scrollHeight
      }
    })
    observer.observe(e)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    setCapabilities(null)
    if (!sid || !capabilitiesChecked || serverVoiceAvailable === false) return
    const controller = new AbortController(),
      timer = setTimeout(() => controller.abort(), 6000)
    void voiceCapabilities(sid, controller.signal)
      .then(v => {
        if (!controller.signal.aborted) setCapabilities(v)
      })
      .catch(() => {
        /* Browser recognition remains independently available. */
      })
      .finally(() => clearTimeout(timer))
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [sid, capabilitiesChecked, serverVoiceAvailable])

  useEffect(() => {
    recognition.current?.cancel()
    recognition.current = null
    setPendingVoice('')
    setVoiceBusy(false)
    setRecording(false)
    setVoiceNote('')
    setVoice(false)
  }, [sid, voiceScope])

  const applyVoice = (text: string) => {
    if (composing.current || latest.current.input.length + text.length > 2000) {
      setPendingVoice(text)
      return
    }
    latest.current.setInput(latest.current.input + text)
    setPendingVoice('')
    setVoice(false)
  }

  const submit = async () => {
    if (!submitting.current && !sendDisabled && !composing.current && input.trim()) {
      submitting.current = true
      const value = input
      try {
        await onSend(value, () => {
          if (latest.current.input === value) setInput('')
        })
      } finally {
        submitting.current = false
      }
    }
  }

  const beginVoice = (e?: React.PointerEvent<HTMLButtonElement>) => {
    if (recognition.current) return
    const Speech = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
    if (!window.isSecureContext) {
      setVoiceNote('当前页面不是安全连接，麦克风不可用。请使用 HTTPS 或本机地址，或继续文字输入。')
      return
    }
    const mime = recordingMime(window.MediaRecorder, capabilities?.accepted_mime_types || [])
    const useRecorded = !Speech || (channel === 'recorded' && capabilitiesChecked && serverVoiceAvailable !== false)
    if (useRecorded && !capabilitiesChecked) {
      setVoiceNote('暂未取得录音转写状态。你可以打字，或使用手机键盘的语音输入。')
      return
    }
    if (useRecorded && serverVoiceAvailable === false) {
      setVoiceNote('录音转写暂不可用，可继续打字，或使用手机键盘的语音输入。')
      return
    }
    if (useRecorded && (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)) {
      setVoiceNote('当前环境不支持语音识别或网页录音，可继续打字，或尝试手机键盘自带的语音输入。')
      return
    }
    if (useRecorded && !capabilities?.configured) {
      setVoiceNote(
        capabilities ? voiceMessage(capabilities.reason || 'voice_not_configured') : '录音转写服务状态尚未取得，可继续打字。',
      )
      return
    }
    if (useRecorded && !mime) {
      setVoiceNote(voiceMessage('voice_format_unsupported'))
      return
    }
    try {
      if (e) e.currentTarget.setPointerCapture(e.pointerId)
    } catch {
      setVoiceNote('当前页面未能保持按住手势，请重试或继续打字。')
      return
    }
    startY.current = e?.clientY ?? 0
    const owner = { sid, voiceScope }
    const owns = () =>
      latest.current.sid === owner.sid &&
      latest.current.voiceScope === owner.voiceScope &&
      latest.current.active
    const callbacks = {
      onRecording: setRecording,
      onActivity: setVoiceBusy,
      onNote: setVoiceNote,
      onProcessing: () => setVoice(false),
      onText: (text: string) => {
        if (owns()) applyVoice(text)
      },
      onDone: () => {
        if (recognition.current === session) recognition.current = null
      },
    }
    const session: VoiceHandle = useRecorded
      ? createRecordedCapture({
          ...callbacks,
          capabilities: capabilities!,
          mime: mime!,
          transcribe: (blob, duration, signal) => uploadRecording(sid, blob, duration, crypto.randomUUID(), signal),
        })
      : createVoiceCapture({ ...callbacks, makeRecognition: () => new Speech() })
    recognition.current = session
    session.start()
  }

  const endVoice = (cancel = false) => {
    if (cancel) recognition.current?.cancel()
    else recognition.current?.stop()
  }

  useEffect(() => {
    const stop = () => {
      if (document.visibilityState !== 'visible') endVoice(true)
    }
    document.addEventListener('visibilitychange', stop)
    return () => document.removeEventListener('visibilitychange', stop)
  }, [])
  useEffect(() => {
    if (!active) endVoice(true)
  }, [active])

  return (
    <div
      className="modern-chat-panel"
      data-reading={chrome.hidden}
      data-composer-pinned={focused || ime || voiceBusy}
    >
      <div className="chat-top-slot">
        <div
          className="chat-chrome-inner"
          aria-hidden={chrome.hidden}
          ref={node => {
            if (node) node.inert = chrome.hidden
          }}
        >
          <header className="assistant-topbar">
            <div className="mobile-header-start">
              <button
                type="button"
                className="mobile-icon-button"
                aria-label="历史对话"
                title="历史对话与新建会话"
                onClick={onHistory}
              >
                <MobileIcon name="menu" size={20} />
              </button>
              <span className="assistant-title">
                <BrandMark size={26} />
                <strong>银行助手</strong>
                <span className="assistant-subtitle-pill">
                  <MobileIcon name="shield" size={12} weight="fill" />
                  实时核验
                </span>
              </span>
            </div>
            <div className="assistant-topbar-actions">
              {onThemeToggle && (
                <button
                  type="button"
                  className="mobile-icon-button"
                  onClick={onThemeToggle}
                  aria-label={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                  title={theme === 'dark' ? '切换浅色模式' : '切换深色模式'}
                >
                  <MobileIcon name={theme === 'dark' ? 'sun' : 'moon'} size={19} />
                </button>
              )}
              <button
                type="button"
                className="account-badge account-trigger"
                aria-label="切换账户"
                title={name + " · 切换或登录账户"}
                disabled={accountBusy}
                onClick={onAccount}
              >
                {name}
              </button>
              <button
                type="button"
                className="mobile-icon-button"
                aria-label="我的"
                title="我的账户"
                onClick={onProfile}
              >
                <MobileIcon name="user" size={20} />
              </button>
              <button
                type="button"
                className="mobile-icon-button"
                aria-label="联系人工客服"
                title="联系人工客服"
                onClick={onSupport}
              >
                <MobileIcon name="headset" size={20} />
              </button>
            </div>
          </header>
        </div>
      </div>

      {top}
      <div ref={scroll} className="modern-chat-feed" tabIndex={0} aria-label="聊天消息">
        {!messages.length && (
          <div className="assistant-landing">
            <div className="assistant-greeting">
              <span className="assistant-greeting-kicker">
                <MobileIcon name="spark" size={14} weight="fill" />
                私人智能银行助理
              </span>
              <h1>你好，{name}，今天想办理什么？</h1>
              <p>直接说出需求，或选择下方快捷业务；凡涉及资金支出，均会生成预览并由你本人二次确认。</p>
            </div>

            <div className="assistant-shortcuts" aria-label="快捷业务">
              {(
                [
                  ['transfer', 'transfer', '智能转账', '向联系人或卡号付款'],
                  ['bill', 'receipt', '账单分析', '查看月度收支与分类'],
                  ['billvision', 'camera', recognitionAvailable === false ? '单据核对' : '单据识图', recognitionAvailable === false ? '手工录入与查看历史' : '识别缴费单或账单入账'],
                  ['wealth', 'wallet', '理财产品', '浏览四类产品并对比'],
                ] as const
              ).map(([target, icon, title, desc]) => (
                <button key={target} type="button" onClick={() => onShortcut?.(target)}>
                  <span className="shortcut-icon-box">
                    <MobileIcon name={icon} size={20} />
                  </span>
                  <strong>{title}</strong>
                  <small>{desc}</small>
                </button>
              ))}
            </div>

            <section className="suggestion-card">
              <h2>试试这样说（点击填入输入框）</h2>
              {[
                '帮我看看本月支出与主要分类',
                '给联系人转一笔钱，先帮我准备预览',
                '分析一下我近期的结余趋势',
              ].map(text => (
                <button
                  key={text}
                  type="button"
                  disabled={loading}
                  onClick={() => {
                    setInput(text)
                    requestAnimationFrame(() => inputRef.current?.focus())
                  }}
                >
                  <span>{text}</span>
                  <span className="suggestion-hint">
                    填入
                    <MobileIcon name="arrow" size={14} />
                  </span>
                </button>
              ))}
            </section>
          </div>
        )}

        {messages.length > 0 && history?.hasMore && (
          <div className="chat-history-bar">
            <button
              className="secondary"
              disabled={history.loading}
              onClick={() => {
                chrome.beforeHistory()
                history.onLoadEarlier()
              }}
            >
              {history.loading ? '正在读取…' : '加载更早消息'}
            </button>
            <small>历史金融数据需要重新查询以保证时效</small>
          </div>
        )}

        {messages.map((m, i) => (
          <MessageBubble
            key={m.id}
            message={m}
            onNext={!loading && i === messages.length - 1 ? () => void onSend('下一页') : undefined}
          />
        ))}
        {taskReview}
        {children}
      </div>

      {chrome.hidden && (
        <div className="reading-restore" aria-label="恢复聊天操作">
          <button
            type="button"
            onClick={() => {
              chrome.show()
              requestAnimationFrame(() => inputRef.current?.focus())
            }}
          >
            继续输入
          </button>
          <button type="button" onClick={chrome.latest}>
            回到最新
          </button>
        </div>
      )}

      <div className="chat-composer-slot">
        <div
          className="chat-chrome-inner"
          aria-hidden={chrome.hidden}
          ref={node => {
            if (node) node.inert = chrome.hidden
          }}
        >
          <div className="modern-composer" onFocusCapture={chrome.show}>
            {composerTools}
            {sendBlocked && !loading && (
              <p className="composer-status" role="status">
                请先核实上一条消息的处理状态后再发送，当前草稿可继续编辑。
              </p>
            )}
            {!automatic && (
              <fieldset className="intent-switch" disabled={loading}>
                <label>
                  <input type="radio" checked={mode === 'analysis'} onChange={() => setMode('analysis')} />
                  查询 / 分析
                </label>
                <label>
                  <input type="radio" checked={mode === 'action'} onChange={() => setMode('action')} />
                  办理业务
                </label>
              </fieldset>
            )}
            {voice &&
              capabilities?.configured &&
              !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition) && (
                <label className="voice-channel">
                  语音通道
                  <select
                    aria-label="语音通道"
                    value={channel}
                    disabled={voiceBusy}
                    onChange={e => setChannel(e.target.value as 'browser' | 'recorded')}
                  >
                    <option value="browser">浏览器识别</option>
                    <option value="recorded">录音后转写</option>
                  </select>
                </label>
              )}
            {!!pendingVoice && (
              <div className="voice-note">
                <p>识别文字已保留，正在组词或草稿较长，尚未插入。</p>
                <details>
                  <summary>查看待插入文字</summary>
                  <p>{pendingVoice}</p>
                </details>
                <button type="button" className="secondary" onClick={() => applyVoice(pendingVoice)}>
                  插入当前草稿
                </button>
              </div>
            )}
            {voiceNote && (
              <p className="voice-note" role="status">
                {voiceNote}
              </p>
            )}
            <div className={`compose-row ${recording ? 'recording' : ''}`}>
              <button
                type="button"
                aria-label={voice ? '切换文字输入' : '切换语音输入'}
                title={voice ? '切换文字输入' : '按住说话'}
                onClick={() => {
                  endVoice(true)
                  const browserVoice = !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition)
                  if (!voice && (!capabilitiesChecked || serverVoiceAvailable === false) && !browserVoice) {
                    setVoiceNote(capabilitiesChecked ? '当前语音输入不可用，可继续打字，或使用手机键盘的语音输入。' : '暂未取得录音转写状态。你可以打字，或使用手机键盘的语音输入。')
                    return
                  }
                  setVoice(!voice)
                  setVoiceNote('')
                }}
              >
                <MobileIcon name="voice" size={20} weight={voice ? 'fill' : 'regular'} />
              </button>
              {voice && (
                <button
                  type="button"
                  className="hold-to-talk"
                  aria-label="按住说话"
                  onPointerDown={beginVoice}
                  onKeyDown={e => {
                    if (e.key !== ' ' && e.key !== 'Enter') return
                    e.preventDefault()
                    if (!e.repeat) beginVoice()
                  }}
                  onKeyUp={e => {
                    if (e.key !== ' ' && e.key !== 'Enter') return
                    e.preventDefault()
                    endVoice()
                  }}
                  onBlur={() => endVoice(true)}
                  onPointerUp={() => endVoice()}
                  onPointerCancel={() => endVoice(true)}
                  onPointerMove={e => {
                    if (recording && startY.current - e.clientY > 60) endVoice(true)
                  }}
                  onContextMenu={e => e.preventDefault()}
                >
                  {recording ? '松开结束 · 上滑取消' : voiceBusy ? '正在处理语音…' : '按住说话'}
                </button>
              )}
              <input
                ref={inputRef}
                hidden={voice}
                aria-label="输入需求"
                value={input}
                maxLength={2000}
                onFocus={() => setFocused(true)}
                onBlur={() => setFocused(false)}
                onChange={e => setInput(e.target.value)}
                onCompositionStart={() => {
                  composing.current = true
                  setIme(true)
                }}
                onCompositionEnd={() => {
                  composing.current = false
                  setIme(false)
                }}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit()
                }}
                placeholder={
                  paused
                    ? '人工服务期间可保留草稿…'
                    : loading
                      ? '可继续编辑下一条草稿，回复结束后发送'
                      : '输入银行业务需求（如：查余额、本月消费、准备转账）'
                }
                autoComplete="off"
              />
              {!voice && input.trim() ? (
                <button
                  type="button"
                  className="send-message"
                  aria-label={loading ? '正在处理上一条消息' : '发送'}
                  title="发送消息"
                  aria-busy={loading}
                  disabled={sendDisabled}
                  onClick={() => void submit()}
                >
                  <MobileIcon name="send" size={18} weight="fill" />
                </button>
              ) : (
                <button
                  type="button"
                  aria-label="添加图片或文件"
                  title="上传账单或缴费单据"
                  onClick={onAttach}
                >
                  <MobileIcon name="plus" size={21} />
                </button>
              )}
              <button
                type="button"
                aria-label="全部服务"
                title="打开全部银行业务入口"
                onClick={onServices}
              >
                <MobileIcon name="grid" size={20} />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
